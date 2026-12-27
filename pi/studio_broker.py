"""Scoped local SDK broker. Never nest its ownership lock with SDK or file IO."""

from collections import OrderedDict, deque
from dataclasses import dataclass, field, fields
import copy, hashlib, json, secrets, threading, time, uuid
from typing import Any
from .studio_models import StudioError, json_value
from .studio_runtime import COMMAND_ACTIONS, StudioRuntime
from .studio_storage import CaptureCatalog
from .research_studio import ResearchState
from .research_models import ResearchError
from . import (
    CaptureReader,
    CaptureIncompleteError,
    CaptureFormatError,
    ReaderLimits,
    ReplaySession,
    ReplaySource,
    ReplayConfig,
    ReplayError,
    ReplayTimeout,
    FaultSession,
    FaultCampaign,
    DiagnosticEngine,
    DiagnosticConfig,
    observe,
    DiagnosticObservation,
    EventTimeout,
    InvalidStateError,
)

LEASE = 120
# Stopping something is possible even when a page has used all its requests.
_ALWAYS = frozenset(("cancel", "close", "logout", "cancel_command", "record_stop", "disconnect"))
_PLAY_SPEEDS = (0.25, 1, 4, 16)
_PLAY_ROUNDS = 8
READER_LIMITS = ReaderLimits(max_file_bytes=32 * 1024 * 1024)
REPLAY_CONFIG = ReplayConfig(
    max_records=10000,
    max_pending_records=32,
    max_pending_bytes=1 << 20,
    reader_limits=READER_LIMITS,
)


@dataclass
class _Browser:
    browser_id: str
    expires: float
    busy: bool = False
    closing: bool = False
    experiment: Any = None
    snapshot: Any = None
    experiment_kind: str = "replay"
    campaign: object = None
    inspected: object = None
    events: Any = None
    event_items: deque = field(default_factory=lambda: deque(maxlen=16))
    outputs: deque = field(default_factory=lambda: deque(maxlen=16))
    cache: OrderedDict = field(default_factory=OrderedDict)
    requests: set = field(default_factory=set)
    live_diagnostics: DiagnosticEngine = field(
        default_factory=lambda: DiagnosticEngine(
            DiagnosticConfig(max_findings=32, max_sources=32)
        )
    )
    experiment_diagnostics: DiagnosticEngine = field(
        default_factory=lambda: DiagnosticEngine(
            DiagnosticConfig(max_findings=32, max_sources=1)
        )
    )
    retired_findings: int = 0
    observation: object = None
    research: ResearchState = field(default_factory=ResearchState)
    source: object = None  # The client that events and live diagnostics belong to.
    play: dict | None = None


def _decimal(value, signed=False):
    if type(value) is str:
        if (
            not value
            or len(value) > 20
            or not value.isascii()
            or (value.startswith("-") and not signed)
            or not value.removeprefix("-").isdigit()
        ):
            raise StudioError("invalid_integer")
        result = int(value)
        if str(result) != value:
            raise StudioError("noncanonical_integer")
    elif type(value) is int:
        result = value
    else:
        raise StudioError("invalid_integer")
    if not (
        (-(1 << 63) <= result < (1 << 63)) if signed else (0 <= result < (1 << 64))
    ):
        raise StudioError("integer_range")
    return result


def _campaign(values):
    if type(values) is not dict or len(values) > 20:
        raise StudioError("invalid_campaign")
    values = values.copy()
    for name in ("seed", "movement_delta"):
        if name in values:
            values[name] = _decimal(values[name], name == "movement_delta")
    try:
        campaign = FaultCampaign.from_dict(values)
    except (TypeError, ValueError):
        raise StudioError("invalid_campaign") from None
    if (
        campaign.max_outputs > 50000
        or campaign.max_source_records > 10000
        or campaign.max_affected > 10000
        or len(campaign.target_sequences) > 256
    ):
        # Apply tighter Studio defaults only when the caller did not override them.
        if any(
            name in values and getattr(campaign, name) > bound
            for name, bound in [
                ("max_outputs", 50000),
                ("max_source_records", 10000),
                ("max_affected", 10000),
            ]
        ):
            raise StudioError("campaign_limit")
        values = {
            **values,
            "max_outputs": min(campaign.max_outputs, 50000),
            "max_source_records": min(campaign.max_source_records, 10000),
            "max_affected": min(campaign.max_affected, 10000),
        }
        if len(campaign.target_sequences) > 256:
            raise StudioError("campaign_limit")
        campaign = FaultCampaign.from_dict(values)
    return campaign


def _small_payload(payload):
    result = {}
    truncated = len(payload) > 8
    keys = sorted(
        payload,
        key=lambda key: (
            key not in ("symbol", "movement_micro_pct", "index", "state"),
            key,
        ),
    )
    for key in keys[:8]:
        value = payload[key]
        if type(value) is str:
            truncated |= len(value) > 128
            value = value[:128]
        elif type(value) not in (bool, int, float, type(None)):
            value = "[structured value omitted]"
            truncated = True
        result[key] = json_value(value)
    return result, truncated


def _output(event):
    derived = hasattr(event, "original")
    record = event.original if derived else event.record
    payload, truncated = _small_payload(event.payload if derived else record.payload)
    original, cut = _small_payload(record.payload)
    return dict(
        output_sequence=event.output_sequence if derived else record.seq,
        original_sequence=record.seq,
        logical_ns=str(event.effective_ns if derived else record.logical_ns),
        kind=record.kind,
        derived=derived,
        payload=payload,
        original_payload=original,
        original=dict(
            capture_id=record.capture_id,
            session_id=record.session_id,
            generation=record.generation,
            seq=record.seq,
            logical_ns=str(record.logical_ns),
        ),
        campaign_id=event.campaign_id if derived else None,
        transformation=event.transformation if derived else None,
        copy_index=event.copy_index if derived else 0,
        truncated=bool(truncated or cut),
    )


def _software():
    """The running package's own version; release and qualification are not inferred from it."""
    from .version import __version__

    return dict(version=__version__, development=".dev" in __version__)


def _engines():
    """Engines installed in this server process and what "auto" selects.

    The session's selected data plane is not reported by the SDK, so it is not claimed here.
    """
    from .capture_selection import capture_engines
    from .dataplane_selection import data_planes

    try:
        return dict(scope="installed_in_server_process", data_plane=data_planes(), capture=capture_engines())
    except Exception:
        return None

class StudioBroker:
    """Browser sessions over one runtime, which this broker closes.

    Without a runtime, client belongs to the calling program and Studio only watches it.
    """

    def __init__(self, client, capture_root, *, clock=time.monotonic, runtime=None):
        self.runtime = StudioRuntime(client=client) if runtime is None else runtime
        self.catalog = CaptureCatalog(capture_root)
        self.runtime.on_recording = self.catalog.refresh
        self._clock = clock
        self._lock = threading.Lock()
        self._sessions = {}
        self._closed = False
        self._storage_error = None

    def open_session(self):
        owner = _Browser(str(uuid.uuid4()), self._clock() + LEASE)
        self._follow(owner)
        with self._lock:
            rejected = self._closed or len(self._sessions) >= 4
            if not rejected:
                token = secrets.token_urlsafe(32)
                self._sessions[token] = owner
        if rejected:
            if owner.events is not None:
                owner.events.close()
            raise StudioError("session_limit_or_closed", 409)
        return dict(
            session_token=token, browser_id=owner.browser_id, lease_seconds=LEASE
        )

    def _follow(self, owner):
        """Subscribe to the present session; a new one starts with its own findings."""
        client = self.runtime.client
        if client is None or client is owner.source:
            return client
        if owner.events is not None:
            owner.events.close()
            owner.events = None
        if owner.source is not None:
            owner.retired_findings += owner.live_diagnostics.snapshot().retained
            owner.live_diagnostics = DiagnosticEngine(
                DiagnosticConfig(max_findings=32, max_sources=32)
            )
            owner.observation = None
        owner.source = client
        try:
            owner.events = client.events(capacity=16)
        except Exception:
            owner.events = None
        return client

    def _begin(self, token):
        now = self._clock()
        with self._lock:
            owner = self._sessions.get(token) if type(token) is str else None
            if owner is None:
                raise StudioError("session_unavailable", 410)
            if self._closed or owner.closing or now >= owner.expires:
                owner.closing = True
                raise StudioError("session_expired", 410)
            if owner.busy:
                raise StudioError("request_in_progress", 409)
            owner.busy = True
            owner.expires = now + LEASE
            return owner

    def _end(self, token, owner):
        with self._lock:
            owner.busy = False
            closing = owner.closing
        if closing:
            self._retire(token, owner)

    def _experiment(self, owner):
        if owner.experiment is None:
            return None
        return dict(
            kind=owner.experiment_kind,
            id=owner.experiment.replay_id,
            status=json_value(owner.experiment.status()),
            campaign=owner.campaign.to_dict() if owner.campaign is not None else None,
        )

    def _diagnostics(self, owner, acquisition):
        now = time.monotonic_ns()
        if acquisition is not None:
            observation = observe(acquisition)
            try:
                owner.live_diagnostics.evaluate(
                    observation, now_ns=max(now, observation.timestamp_ns)
                )
                owner.observation = observation
            except ValueError:
                pass
        elif owner.observation is not None:
            old = owner.observation
            missing = DiagnosticObservation(
                old.kind,
                old.source_id,
                old.generation,
                now,
                old.provenance,
                {},
                old.identities,
                old.clock_domain,
            )
            owner.live_diagnostics.evaluate(missing, now_ns=now)
        status = None if owner.experiment is None else owner.experiment.status()
        if status is not None and status.state != "preparing":  # Until then its source is unknown.
            owner.experiment_diagnostics.evaluate(observe(status, timestamp_ns=now), now_ns=now)
        live = owner.live_diagnostics.snapshot()
        experiment = owner.experiment_diagnostics.snapshot()
        findings = list(live.findings) + list(experiment.findings)
        accounting = {
            label: {
                f.name: json_value(getattr(snapshot, f.name))
                for f in fields(snapshot)
                if f.name != "findings"
            }
            for label, snapshot in [("live", live), ("experiment", experiment)]
        }
        accounting["retired_experiment_findings"] = owner.retired_findings
        return (
            findings,
            accounting,
            live.evicted + experiment.evicted + owner.retired_findings,
        )

    def status(self, token, offset=0):
        if type(offset) is not int or not 0 <= offset <= 1024:
            raise StudioError("invalid_offset")
        owner = self._begin(token)
        try:
            client = self._follow(owner)
            acquisition, error = None, "no_session"
            if client is not None:
                try:
                    acquisition, error = client.observability(), None
                except Exception:
                    error = "observation_unavailable"
            else:
                owner.observation = None  # A session that ended on request is not stale.
            if owner.events is not None:
                for _ in range(8):
                    try:
                        owner.event_items.append(json_value(owner.events.get(0)))
                    except (EventTimeout, InvalidStateError):
                        break
            findings, accounting, evicted = self._diagnostics(owner, acquisition)
            return dict(
                schema_version=1,
                browser=dict(
                    id=owner.browser_id, lease_seconds=LEASE, closing=owner.closing
                ),
                acquisition=json_value(acquisition),
                acquisition_error=error,
                observation_age_ns=max(
                    0, time.monotonic_ns() - acquisition.timestamp_ns
                )
                if acquisition
                else None,
                server_time_ns=str(time.monotonic_ns()),
                captures=self.catalog.items(),
                capture_inspection=owner.inspected,
                experiment=self._experiment(owner),
                outputs=list(owner.outputs),
                research=json_value(owner.research.summary()),
                diagnostics=dict(
                    findings=json_value(findings[offset : offset + 8]),
                    offset=offset,
                    retained=len(findings),
                    evicted=evicted,
                    accounting=accounting,
                ),
                events=dict(
                    items=list(owner.event_items),
                    status=json_value(owner.events.status()) if owner.events else None,
                    availability="available" if owner.events else "unavailable",
                ),
                capabilities=dict(
                    capture_inspection=True,
                    capture_creation=self.runtime.owned,
                    live_control=self.runtime.owned,
                    result_export=True,
                ),
                limits=dict(
                    sessions=4,
                    experiments=4,
                    pending_records=32,
                    output_history=16,
                    finding_page=8,
                    capture_bytes=32 * 1024 * 1024,
                ),
                limitations=[
                    "Local software evidence; no physical qualification.",
                    "Studio records into the capture directory given at the start and nowhere else."
                    if self.runtime.owned
                    else "Capture creation remains an explicit SDK/operator workflow.",
                    "Finite waits do not interrupt arbitrary filesystem IO.",
                ],
                software=_software(),
                engines=_engines(),
            )
        finally:
            self._end(token, owner)

    def runtime_view(self, token, after=0, records: int | None = 0, timing=True):
        """The session snapshot for one page. While it plays a replay, this also moves it on."""
        owner = self._begin(token)
        try:
            view = self.runtime.view(after, records, timing)
            view["playing"] = self._play(owner)
            return view
        finally:
            self._end(token, owner)

    def _play(self, owner):
        """Move the logical clock by the time since the last request, within fixed bounds.

        If the page asks late or a recording is dense, playback is slower than asked. It never
        skips a record: the clock moves on only after everything before it was read.
        """
        play, run = owner.play, owner.experiment
        if play is None or run is None:
            owner.play = None
            return None
        now = self._clock()
        if not play["behind"]:
            passed = min(5.0, max(0.0, now - play["asked"]))
            play["target"] += int(passed * play["speed"] * 1_000_000_000)
        play["asked"] = now
        play["behind"] = True
        try:
            for _ in range(_PLAY_ROUNDS):
                done = False
                state = run.status().state
                if state == "exhausted":
                    done = True  # The file has ended. Only waiting records are left to read.
                elif state != "running":
                    try:
                        run.advance_to(play["target"], timeout=0.02)
                        done = True
                    except ReplayTimeout:
                        pass
                read = self._read(owner, run, 32)
                if done and len(read) < 32:
                    play["behind"] = False
                    break
        except (ReplayError, ValueError):
            owner.play = None
            return None
        if run.status().complete:
            owner.play = None
            return None
        return dict(speed=play["speed"], logical_ns=str(play["target"]), behind=play["behind"])

    def _read(self, owner, run, limit):
        outputs = []
        for _ in range(limit):
            try:
                event = run.read(0)
            except ReplayTimeout:
                break
            if event is None:
                break
            owner.research.record(event)
            output = _output(event)
            owner.outputs.append(output)
            outputs.append(output)
        return outputs

    def act(self, token, request_id, action, arguments):
        if (
            type(request_id) is not str
            or not 1 <= len(request_id) <= 128
            or not request_id.isascii()
            or not request_id.isprintable()
        ):
            raise StudioError("invalid_request_id")
        if type(arguments) is not dict or type(action) is not str:
            raise StudioError("invalid_action")
        try:
            signature = hashlib.sha256(
                json.dumps(
                    [action, arguments], sort_keys=True, allow_nan=False
                ).encode()
            ).hexdigest()
        except (TypeError, ValueError):
            raise StudioError("invalid_arguments") from None
        owner = self._begin(token)
        try:
            if request_id in owner.cache:
                old, result = owner.cache[request_id]
                if old != signature:
                    raise StudioError("request_id_conflict", 409)
                return copy.deepcopy(result)
            if request_id in owner.requests:
                raise StudioError("request_result_expired", 409)
            if len(owner.requests) >= 256:
                if action not in _ALWAYS:
                    raise StudioError("request_budget_reopen_session", 429)
            else:
                owner.requests.add(request_id)
            result = self._act(owner, action, arguments, request_id)
            result = json_value(result)
            if len(json.dumps(result).encode()) > 65536:
                raise StudioError("result_limit", 503)
            owner.cache[request_id] = (signature, copy.deepcopy(result))
            if len(owner.cache) > 16:
                owner.cache.popitem(last=False)
            return result
        finally:
            self._end(token, owner)

    def _act(self, owner, action, args, request_id):
        if action in COMMAND_ACTIONS:
            return self.runtime.submit(request_id, action, args)
        if action == "cancel_command":
            return self.runtime.cancel(args)
        if action == "connect_options":
            return self.runtime.options(args)
        if action == "experiment_result":
            return self.runtime.experiment_result(args)
        if action in ("compare", "export_result"):
            try:
                return owner.research.action(action, args)
            except ResearchError as error:
                raise StudioError(error.code, 404 if error.code == "stale_result" else 422) from None
        if action == "logout":
            if args:
                raise StudioError("unknown_arguments")
            owner.closing = True
            return dict(pending=True)
        if action in ("inspect", "prepare"):
            allowed = {"capture_id"} | ({"campaign"} if action == "prepare" else set())
            if set(args) - allowed or "capture_id" not in args:
                raise StudioError("unknown_arguments")
            if action == "prepare" and (
                owner.experiment is not None or owner.snapshot is not None
            ):
                raise StudioError("experiment_owned", 409)
            campaign = (
                _campaign(args["campaign"])
                if args.get("campaign") is not None
                else None
            )
            source = self.catalog.snapshot(args["capture_id"])
            if action == "inspect":
                try:
                    try:
                        summary = CaptureReader(
                            source.path, limits=READER_LIMITS
                        ).verify()
                        state = "complete_verified"
                    except CaptureIncompleteError:
                        summary = None
                        state = "incomplete"
                    except CaptureFormatError:
                        summary = None
                        state = "invalid"
                    owner.inspected = dict(
                        state=state,
                        summary=json_value(summary),
                        sha256=source.sha256,
                        limitations=[
                            "Integrity is not authenticated authorship.",
                            "Recovered/partial replay is unsupported.",
                        ],
                    )
                    return dict(capture_inspection=owner.inspected)
                finally:
                    source.close()
            owner.snapshot = source
            owner.campaign = campaign
            owner.experiment_kind = "fault" if campaign else "replay"
            owner.retired_findings += owner.experiment_diagnostics.snapshot().retained
            owner.experiment_diagnostics = DiagnosticEngine(
                DiagnosticConfig(max_findings=32, max_sources=1)
            )
            owner.outputs.clear()
            owner.play = None
            try:
                owner.experiment = (
                    FaultSession(
                        ReplaySource(source.path),
                        campaign=campaign,
                        config=REPLAY_CONFIG,
                    )
                    if campaign
                    else ReplaySession(ReplaySource(source.path), config=REPLAY_CONFIG)
                )
            except Exception:
                source.close()
                owner.snapshot = None
                raise StudioError("experiment_start_failed", 503) from None
            owner.research.attach(campaign, REPLAY_CONFIG)
            pending = False
            try:
                owner.experiment.prepare(timeout=1)
            except ReplayTimeout:
                pending = True
            except ReplayError:
                raise StudioError("preparation_failed", 422) from None
            return dict(pending=pending, experiment=self._experiment(owner))
        if action not in (
            "start",
            "play",
            "step",
            "advance",
            "pause",
            "resume",
            "read",
            "cancel",
            "close",
        ):
            raise StudioError("unknown_action")
        expected = {"experiment_id"} | (
            {"logical_ns"} if action == "advance" else {"speed"} if action == "play" else set()
        )
        if set(args) != expected:
            raise StudioError("invalid_control_arguments")
        run = owner.experiment
        if run is None or args["experiment_id"] != run.replay_id:
            raise StudioError("stale_experiment", 409)
        pending = False
        outputs = []
        if action == "play":
            if type(args["speed"]) not in (int, float) or args["speed"] not in _PLAY_SPEEDS:
                raise StudioError("invalid_speed", 422)
            state = run.status()
            if state.state not in ("ready", "paused"):
                raise StudioError("invalid_transition", 409)
            position = owner.play["target"] if owner.play else max(state.logical_ns or 0, state.origin_ns or 0)
            owner.play = dict(speed=args["speed"], target=position, asked=self._clock(), behind=False)
            return dict(pending=False, experiment=self._experiment(owner), outputs=[])
        if action != "read":
            owner.play = None
        try:
            if action == "advance":
                run.advance_to(_decimal(args["logical_ns"]), timeout=0.5)
            elif action == "step":
                run.step(timeout=0.5)
            elif action == "read":
                outputs = self._read(owner, run, 8)
            elif action == "close":
                before_close = run.status()
                status = run.close(timeout=0.5)
                owner.experiment_diagnostics.evaluate(
                    observe(status, timestamp_ns=time.monotonic_ns()),
                    now_ns=time.monotonic_ns(),
                )
                if status.state == "closed" and not status.worker_alive:
                    owner.snapshot.close()
                    owner.research.archive(before_close, owner.experiment_diagnostics.snapshot())
                    owner.snapshot = None
                    owner.experiment = None
                else:
                    pending = True
            else:
                getattr(run, action)()
        except ReplayTimeout:
            pending = True
        except (ReplayError, ValueError):
            raise StudioError("invalid_transition", 409) from None
        return dict(
            pending=pending, experiment=self._experiment(owner), outputs=outputs
        )

    def _retire(self, token, owner):
        with self._lock:
            if owner.busy:
                return False
            owner.busy = True
        try:
            if owner.experiment is not None:
                status = owner.experiment.close(timeout=0)
                if status.state != "closed" or status.worker_alive:
                    return False
                owner.snapshot.close()
                owner.snapshot = None
                owner.experiment = None
            elif owner.snapshot is not None:
                owner.snapshot.close()
                owner.snapshot = None
            if owner.events is not None:
                owner.events.close()
                owner.events = None
            with self._lock:
                if self._sessions.get(token) is owner:
                    del self._sessions[token]
            return True
        except Exception:
            return False
        finally:
            with self._lock:
                owner.busy = False

    def sweep(self):
        try:
            self.catalog.sweep()
            self._storage_error = None
        except StudioError:
            self._storage_error = "capture_cleanup_pending"
        now = self._clock()
        with self._lock:
            expired = []
            for token, owner in self._sessions.items():
                if now >= owner.expires:
                    owner.closing = True
                if owner.closing and not owner.busy:
                    expired.append((token, owner))
        for token, owner in expired:
            self._retire(token, owner)

    def shutdown(self, timeout: float = 2):
        deadline = time.monotonic() + timeout
        with self._lock:
            self._closed = True
            for owner in self._sessions.values():
                owner.closing = True
        while True:
            self.sweep()
            with self._lock:
                remaining = len(self._sessions)
            if not remaining or time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        runtime_closed = self.runtime.close(max(0.1, deadline - time.monotonic()))
        incomplete = bool(
            remaining or self.catalog.pending_cleanup or self._storage_error or not runtime_closed
        )
        if not incomplete:
            try:
                self.catalog.close()
            except StudioError:
                incomplete = True
        return dict(
            incomplete=incomplete,
            pending_sessions=remaining,
            pending_cleanup=self.catalog.pending_cleanup,
        )
