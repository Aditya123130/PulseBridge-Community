#!/usr/bin/env python3
"""Sanitizer runs and negative controls for the native capture engine.

Sanitizers run the C++ fault check and the Python engine contract. Each negative
control plants one defect in a temporary copy and requires a named test to
notice it, so a passing suite is known to be able to fail.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
ENGINE, ADAPTER, JSON = 'native/capture_engine.cpp', 'pi/_capture_native.py', 'native/json.h'
SHA = 'native/sha256.h'
NATIVE, PROGRAM = 'NativeEngineTests.', 'NativeFaultTests.test_fault_injection_program'
PY, PYTHON = 'PythonEngineTests.', 'pi/capture.py'
SELECTED = ''  # --select: only defects whose name contains this text
EXACT, LAYOUT = NATIVE + 'test_session_boundaries_are_exact', 'InterfaceTests.test_header_is_plain_c_and_every_field_matches'
NATIVE_WAKE, PY_WAKE = 'test_capture_wake_policy.NativeWakeTests.', 'test_capture_wake_policy.PythonWakeTests.'
NATIVE_STAGE, PY_STAGE = 'test_capture_stage_timing.NativeStageTests.', 'test_capture_stage_timing.PythonStageTests.'
MODELS = 'pi/capture_models.py'
NATIVE_PROGRESS, PY_PROGRESS = 'test_capture_progress.NativeProgressTests.', 'test_capture_progress.PythonProgressTests.'
OBSERVATION, OBSERVED = 'pi/runtime_observation.py', 'test_runtime_observation.'
RESEARCH_CLI, INTERRUPT = 'pi/research_cli.py', 'test_research_cli.ResearchCLITests.'
TRANSPORT, SESSION = 'pi/transport.py', 'pi/session.py'
JOBS = 1  # --jobs: planted defects tested side by side

# name, file, original text, defect, test that must fail
DEFECTS = (
    ('interrupted write treated as failure', ENGINE, 'ok = count < 0 && errno == EINTR;', 'ok = false;', PROGRAM),
    ('short write treated as complete', ENGINE, 'done += static_cast<std::size_t>(count);', 'done = buffer_.size();', PROGRAM),
    ('text limit counts characters', PYTHON, "len(text.encode('utf-8')) <= 4096", 'True',
     'test_capture_sample_fastpath.SampleFastPathTests.test_the_limits_of_a_capturable_sample_are_exact'),
    ('system error not kept', ENGINE, 'if (error == 0) error = code;', '(void)code;', PROGRAM),
    ('failed fsync reported as synced', ENGINE, 'if (!output_.sync()) return PB_SYNC_FAILED;', '(void)output_.sync();', PROGRAM),
    ('descriptor closed on failed start', ENGINE, '            output_.release();\n', '', PROGRAM),
    ('engine leaked by destroy', ENGINE, '    delete engine;\n', '', PROGRAM),
    ('writer receives host signals', ENGINE, '            const WriterSignals blocked;\n', '', PROGRAM),
    ('writer buffers not reserved', ENGINE, '            line_.reserve(line + kEnvelope);\n', '', PROGRAM),
    ('cancel checked only per batch', ENGINE, 'if (cancelled_ || primary_ != PB_OK) {', 'if (false) {', PROGRAM),
    ('offer counter wraps', ENGINE, 'if (offered_ == std::numeric_limits<std::uint64_t>::max()) {', 'if (false) {', PROGRAM),
    # A3 (A1-04): offers no longer allocate, so V8.4's 'allocation failure leaves half a
    # record' has no site. These plant the ways the bounded queue buffers can be wrong.
    ('queue buffers not reserved', ENGINE, '            incoming_.bytes.reserve(room);\n            outgoing_.bytes.reserve(room);\n',
     '', PROGRAM),
    # A4-F6: freeing the buffers with free() changes glibc's mmap threshold for the whole host process.
    ('queue buffers from the host heap', ENGINE, 'using QueueBytes = std::basic_string<char, std::char_traits<char>, Mapped<char>>;',
     'using QueueBytes = std::string;', PROGRAM),
    ('queue mapping leaked', ENGINE, '        (void)::munmap(memory, n * sizeof(T));\n', '        (void)memory, (void)n;\n', PROGRAM),
    ('run logger registered for good', 'pi/transport.py', 'logging.Logger("pulsebridge.run."', 'logging.getLogger("pulsebridge.run."',
     'test_resource_ownership.RunLoggerLifetime.test_runs_leave_no_logger_registered'),
    ('bounded encoder grows the buffer', ENGINE, 'if (!over_ && n <= bytes_.capacity() - bytes_.size())',
     'if (!over_)', PROGRAM),
    ('writer named only when it runs', ENGINE, '            pthread_setname_np(writer_.native_handle(), "pb-capture");\n',
     '', PROGRAM),
    ('no room for the record being encoded', ENGINE, 'queued + config_.max_record_bytes);', 'queued);', PROGRAM),
    ('encoded surrogate accepted', JSON, ' || (point >= 0xd800 && point < 0xe000)', '', PROGRAM),
    ('queue limit off by one', ENGINE, 'pending_ >= config_.max_pending_records', 'pending_ > config_.max_pending_records',
     NATIVE + 'test_stalled_writer_hits_queue_limit_without_blocking_acquisition'),
    ('file limit ignores control records', ENGINE, 'reserved_ + size + kControlReserve >', 'reserved_ + size > 4096 +',
     NATIVE + 'test_file_budget_is_never_exceeded'),
    ('hash chain without separator', ENGINE, '        hash.update("\\n", 1);\n', '',
     NATIVE + 'test_complete_capture_is_canonical_and_verifies'),
    ('writer not woken', ENGINE, '            else wake_.notify_one();\n', '',
     NATIVE + 'test_flush_interval_runs_from_the_previous_flush'),
    # Wake policies (V8.5 M08): each defect is a lost or late wakeup a named test must notice.
    ('unarmed writer not woken for a held record', ENGINE,
     'immediate() || !armed_ ||', 'immediate() ||',
     NATIVE_WAKE + 'test_a_partial_batch_is_written_within_the_budget'),
    ('held records ignore queue pressure', ENGINE, 'incoming_.sizes.size() >= target_ || pressure();',
     'incoming_.sizes.size() >= target_;', NATIVE_WAKE + 'test_pressure_wakes_before_the_batch_fills'),
    ('stop waits for a partial batch', ENGINE, 'if (closed_ || take_queued_ ||', 'if (take_queued_ ||', NATIVE_WAKE + 'test_stop_writes_a_partial_batch_at_once'),
    ('policy change holds earlier records', ENGINE, 'take_queued_ = !incoming_.sizes.empty();',
     'take_queued_ = false;', NATIVE_WAKE + 'test_a_new_policy_never_holds_records_admitted_before_it'),
    ('adaptive size never collapses', ENGINE, 'if (gap >= budget && gap >= 16 * ewma) {',
     'if (false) {', NATIVE_WAKE + 'test_adaptive_grows_at_high_rate_and_collapses_when_idle'),
    # V8.5 A4 corrective (A4-F1): the stabilised controller.
    ('adaptive changes without dwell', ENGINE, 'if (since < kDwell) return target;', '', PROGRAM),
    ('adaptive without hysteresis', ENGINE, 'if (q4 >= 6 * target + 2 && target < max_batch)',
     'if (q4 >= 4 * target + 4 && target < max_batch)', PROGRAM),
    # Owner decision of 2026-12-24: batches of 16 until pb_engine_set_wake.
    ('default policy wakes per record', ENGINE, "policy_{PB_WAKE_BATCH, 16, 2'000'000}",
     "policy_{PB_WAKE_IMMEDIATE, 16, 2'000'000}", PROGRAM),
    ('default policy takes other batches', ENGINE, "policy_{PB_WAKE_BATCH, 16, 2'000'000}",
     "policy_{PB_WAKE_BATCH, 64, 2'000'000}", PROGRAM),
    ('default policy holds past a short flush interval', ENGINE,
     '        policy_.budget_ns = std::min(policy_.budget_ns, config_.flush_interval_ns);\n', '', PROGRAM),
    ('default policy holds the lifecycle record', ENGINE, 'bool take_queued_ = true;', 'bool take_queued_ = false;',
     PROGRAM),
    ('adaptive never restores after idle', ENGINE, 'if (target == 1 && 3 * q4 + 6 > 8 * remembered)',
     'if (false)', PROGRAM),
    ('flush times not kept', ENGINE, 'if (unflushed_.size() < PB_STAGE_FLUSH_CAPACITY) unflushed_.push_back(admitted);',
     'if (false) unflushed_.push_back(admitted);', NATIVE_STAGE + 'test_every_written_record_is_timed_once_per_stage'),
    ('flush times past capacity not counted', ENGINE, 'else ++stages_.dropped;', 'else {}',
     NATIVE_STAGE + 'test_records_beyond_the_flush_capacity_are_counted_as_dropped'),
    ('timing off keeps measurements', ENGINE, '            stages_ = {};\n', '',
     NATIVE_STAGE + 'test_turning_timing_off_discards_what_was_measured'),
    ('flush interval runs from the record', ENGINE, 'return last_flush_ + nanoseconds', 'return oldest_ + nanoseconds',
     NATIVE + 'test_flush_interval_runs_from_the_previous_flush'),
    # V8.5 A4-F8: a deadline inside a batch must flush all of it, not the first record after it.
    ('flush deadline served inside a batch', ENGINE, 'if (since_flush_ >= config_.flush_records && !flush()) {',
     'if (flush_due() && !flush()) {', PROGRAM),
    ('batch taken late flushed one record at a time', ENGINE, 'if (since_flush_ >= config_.flush_records && !flush()) {',
     'if (flush_due() && !flush()) {', NATIVE + 'test_a_batch_taken_after_the_flush_deadline_is_flushed_whole'),
    ('Python: flush deadline served inside a batch', PYTHON, 'self.config.flush_records or not left and',
     'self.config.flush_records or', PY + 'test_a_flush_deadline_at_any_position_of_a_batch_flushes_the_batch'),
    ('stale generation admitted', ENGINE, 'if (generation != config_.generation) {', 'if (generation == 0) {',
     NATIVE + 'test_direct_stale_generation_is_refused'),
    ('late cancel rewrites a finished result', ENGINE, '        if (exited_) return;\n', '', PROGRAM),
    ('finished writer called timed out', 'pi/capture.py', 'if not ended and self._shutdown is None:',
     'if self._thread.is_alive() and self._shutdown is None:', 'PythonEngineTests.test_a_finished_writer_is_not_timed_out'),
    # Since D-11 a capture can't be both complete and cancelled, so swapping the order of those two
    # states changes nothing and can't be detected. The D-09 test now rests on two defences (the
    # decided-footer check and that order), so no single planted defect can fail it; the
    # decided-footer checks below are each noticed by the D-11 tests instead.
    ('late cancel counts after the footer', ENGINE, 'cancelled_ || (cancel && !decided_);', 'cancelled_ || cancel;',
     NATIVE + 'test_late_cancel_after_a_timed_out_stop_changes_nothing'),
    ('late cancel counts after the footer, C++ check', ENGINE, 'cancelled_ || (cancel && !decided_);',
     'cancelled_ || cancel;', PROGRAM),
    ('cancelled capture called complete', ENGINE, 'primary_ == PB_OK && !cancelled_ && rejected_ == 0 && discarded_ == 0',
     'primary_ == PB_OK && rejected_ == 0', NATIVE + 'test_cancel_accounts_for_every_record'),
    ('join timeout not recorded', ENGINE, 'if (record && shutdown_ == PB_OK)', 'if (record && shutdown_ != PB_OK)',
     NATIVE + 'test_broken_pipe_and_slow_reader'),
    ('interrupted start closes the engine descriptor', ADAPTER, 'if self._engine.value is None:', 'if True:',
     NATIVE + 'test_interrupt_after_native_start_stops_the_engine'),
    ('dropped handle never released', ADAPTER, '    def __del__(self):', '    def unused(self):',
     NATIVE + 'test_dropped_handle_finishes_and_releases_everything'),
    ('truncated library is mapped', ADAPTER, 'if not _whole(Path(path)):', 'if False:',
     'SelectionTests.test_every_unusable_library_falls_back_with_its_reason'),
    ('struct sizes not compared', ADAPTER, '(*sizes) != 1', '(*sizes) == 2',
     'SelectionTests.test_incompatible_libraries_are_refused'),
    ('native failure hidden by fallback', 'pi/capture_selection.py', "        if engine == 'native':", '        if False:',
     'SelectionTests.test_every_unusable_library_falls_back_with_its_reason'),
    ('record limit off by one', ENGINE, 'if (size > config_.max_record_bytes ||', 'if (size >= config_.max_record_bytes ||',
     PROGRAM),
    ('byte limit off by one', ENGINE, 'size > config_.max_pending_bytes', 'size >= config_.max_pending_bytes', PROGRAM),
    ('file limit off by one', ENGINE, 'kControlReserve > config_.max_file_bytes', 'kControlReserve >= config_.max_file_bytes',
     PROGRAM),
    ('duration limit off by one', ENGINE, 'logical <= config_.max_duration_ns', 'logical < config_.max_duration_ns', PROGRAM),
    ('high-water bytes not kept', ENGINE, '        high_bytes_ = std::max(high_bytes_, pending_bytes_);\n', '', PROGRAM),
    ('saved tail repeats written bytes', ENGINE, '        buffer_.erase(0, done);\n', '        if (ok) buffer_.clear();\n', PROGRAM),
    ('stop does not wake the writer', ENGINE, '        cancelled_ = cancelled_ || (cancel && !decided_);\n        wake_.notify_all();\n',
     '        cancelled_ = cancelled_ || (cancel && !decided_);\n', PROGRAM),
    ('later error replaces the first', ENGINE, 'if (primary_ == PB_OK) primary_ = code;', 'primary_ = code;',
     NATIVE + 'test_stalled_writer_hits_queue_limit_without_blocking_acquisition'),
    ('sequence number repeated', ENGINE, 'pb::append_integer(out, admitted_ + 1);', 'pb::append_integer(out, admitted_);',
     NATIVE + 'test_complete_capture_is_canonical_and_verifies'),
    ('running engine destroyed', ENGINE, 'if (pb_engine_join(engine, 0, 0) == 0) return EBUSY;',
     'if (pb_engine_join(engine, 0, 0) == 0) return 0;', NATIVE + 'test_destroy_refuses_a_running_writer'),
    ('sample captured twice', SESSION, '                if capture._offer_sample(row, source_kind, self._generation):\n',
     '                capture._offer_sample(row, source_kind, self._generation)\n'
     '                if capture._offer_sample(row, source_kind, self._generation):\n', EXACT),
    ('first sample after attaching skipped', 'pi/session.py',
     '            if capture is not None:\n                # Fixed',
     '            if capture is not None and getattr(self, "seen", None) is not capture:\n'
     '                self.seen = capture\n            elif capture is not None:\n                # Fixed', EXACT),
    ('interface version not compared', ADAPTER, '!= ABI_VERSION', '== 0', 'SelectionTests.test_incompatible_libraries_are_refused'),
    ('two status fields swapped', 'native/pb_capture.h', 'offered, admitted, rejected, written, failed, discarded;',
     'offered, rejected, admitted, written, failed, discarded;', LAYOUT),
    ('error codes shifted', ADAPTER, "'queue_limit',\n", "'byte_limit',\n", 'InterfaceTests.test_error_codes_match_the_header'),
    ('failed join escapes the C ABI', ENGINE,
     '} catch (...) {  // A failed thread join leaves the writer owned, as a timeout does.\n        return 0;',
     '} catch (...) {  // A failed thread join leaves the writer owned, as a timeout does.\n        throw;', PROGRAM),
    ('writer exception escapes its thread', ENGINE,
     '} catch (...) {  // Unexpected: nothing above allocates. Still fail visibly.\n            code = PB_WRITE_FAILED;',
     '} catch (...) {  // Unexpected: nothing above allocates. Still fail visibly.\n            throw;', PROGRAM),
    # Python engine. Each defect breaks one property named in the test that must notice it.
    ('Python: late cancel counts after the footer', PYTHON, 'self._cancelled or (cancel and not self._decided)',
     'self._cancelled or cancel', PY + 'test_late_cancel_after_a_timed_out_stop_changes_nothing'),
    ('Python: cancel does not discard queued records', PYTHON,
     'if self._cancelled or self._primary is not None:\n                        self._discard_locked()',
     'if self._primary is not None:\n                        self._discard_locked()',
     PY + 'test_cancel_after_a_timed_out_stop_still_discards'),
    ('Python: cancelled capture called complete', PYTHON, 'complete=not (self._primary or self._cancelled or',
     'complete=not (self._primary or', PY + 'test_cancel_with_nothing_left_to_discard_is_still_a_cancel'),
    ('Python: timed-out stop called complete', PYTHON, 'not self._cleanup and not self._shutdown)',
     'not self._cleanup)', PY + 'test_late_cancel_after_a_timed_out_stop_changes_nothing'),
    ('Python: queued records not named in the timeout', PYTHON, "'drain_timeout' if self._pending else 'cleanup_timeout'",
     "'cleanup_timeout'", PY + 'test_cancel_after_a_timed_out_stop_still_discards'),
    ('Python: later error replaces the first', PYTHON, '        if self._primary is None:\n            self._primary = code\n',
     '        self._primary = code\n', PY + 'test_stalled_writer_hits_queue_limit_without_blocking_acquisition'),
    ('Python: queue limit off by one', PYTHON, 'self._pending >= self.config.max_pending_records',
     'self._pending > self.config.max_pending_records', PY + 'test_stalled_writer_hits_queue_limit_without_blocking_acquisition'),
    ('Python: failed fsync blamed on the flush', PYTHON, "stage = 'sync_failed'", "stage = 'flush_failed'",
     PY + 'test_sync_failure_on_pipe'),
    ('Python: failed close not reported', PYTHON, "                    self._cleanup = 'close_failed'",
     '                    pass', PY + 'test_full_device'),
    ('Python: file left open', PYTHON, '            try:\n                self._file.close()\n',
     '            try:\n                pass\n', PY + 'test_no_thread_or_descriptor_is_left'),
    ('Python: error after the footer hidden', PYTHON, "                self._fail_locked(stage)\n                self._discard_locked()",
     "                self._discard_locked()", PY + 'test_failure_after_the_footer_is_still_reported'),
    ('Python: unarmed writer not woken for a held record', PYTHON,
     'return not self._armed or len(self._queue) >= self._target or self._pressure()',
     'return len(self._queue) >= self._target or self._pressure()',
     PY_WAKE + 'test_a_partial_batch_is_written_within_the_budget'),
    ('Python: stop waits for a partial batch', PYTHON,
     'if self._wake_mode == 0 or self._closed or len(self._queue) >= self._target',
     'if self._wake_mode == 0 or len(self._queue) >= self._target', PY_WAKE + 'test_stop_writes_a_partial_batch_at_once'),
    ('Python: adaptive size never collapses', PYTHON, 'if gap >= self.budget and gap >= 16 * self.ewma:',
     'if False:', PY_WAKE + 'test_adaptive_grows_at_high_rate_and_collapses_when_idle'),
    ('Python: adaptive changes without dwell', PYTHON, '        if self.since < self.DWELL:\n            return target\n',
     '', 'test_capture_wake_policy.AdaptiveControllerTests.test_the_dwell_applies_to_growth_and_reduction'),
    ('Python: adaptive without hysteresis', PYTHON, 'if q4 >= 6 * target + 2 and target < self.max_batch:',
     'if q4 >= 4 * target + 4 and target < self.max_batch:',
     # Uniformly jittered stationary rates do not oscillate even without the band; the
     # shared trace (identical to the native check) notices any change of arithmetic.
     'test_capture_wake_policy.AdaptiveControllerTests.test_the_native_engine_gives_the_same_trace'),
    ('Python: adaptive never restores after idle', PYTHON, 'if target == 1 and 3 * q4 + 6 > 8 * remembered:',
     'if False:', 'test_capture_wake_policy.AdaptiveControllerTests.'
     'test_an_idle_gap_collapses_at_once_and_a_burst_cycle_costs_two_changes'),
    ('Python: flush times kept past capacity', PYTHON, 'if len(self._unflushed) < STAGE_FLUSH_CAPACITY:', 'if True:',
     PY_STAGE + 'test_records_beyond_the_flush_capacity_are_counted_as_dropped'),
    ('unmeasured sync reported as zero', MODELS, "sync_ns=raw['sync_ns'] if raw['synced'] else None",
     "sync_ns=raw['sync_ns']", PY_STAGE + 'test_every_written_record_is_timed_once_per_stage'),
    ('time stamps truncated', ENGINE, 'number(",\\"received_ns\\":", s.received_ns);',
     'number(",\\"received_ns\\":", static_cast<std::uint32_t>(s.received_ns));',
     'DifferentialTests.test_engines_agree_on_random_captures'),
    # V8.5 A4: the co-located immediate policy and the budget of partial batches.
    ('A4: co-located notify dropped', ENGINE,
     '        if (notify) wake_.notify_one();  // Only IMMEDIATE_COLOCATED defers it; see admit.\n', '', PROGRAM),
    ('A4: writer keeps its placement under another policy', ENGINE,
     'placeable_ = pthread_setaffinity_np(pthread_self(), sizeof own_cpus_, &own_cpus_) == 0;',
     'placeable_ = true;', PROGRAM),
    ('A4: partial batch not woken at its budget', ENGINE, '                auto until = std::min(due, limit);',
     '                auto until = limit;', PROGRAM),
    # V8.5 A5: progress, loss, durability, pressure, stage times and epochs.
    ('A5: refusal after close not counted', ENGINE, '            ++progress_.refused_closed;\n', '', PROGRAM),
    ('A5: refusal of a stale generation not counted', ENGINE, '            ++progress_.refused_generation;\n', '', PROGRAM),
    ('A5: negative stage recorded', ENGINE, 'if (to < from) {', 'if (false) {', PROGRAM),
    ('A5: durable without a sync', ENGINE, 'if (synced_) out.flags |= PB_PROGRESS_DURABLE;',
     'out.flags |= PB_PROGRESS_DURABLE;', PROGRAM),
    ('A5: buffered records called flushed', ENGINE, 'progress_.flushed = written_;  // Every line',
     'progress_.flushed = admitted_;  // Every line', PROGRAM),
    ('A5: acceptance counted twice', ENGINE, '        ++admitted_;\n', '        admitted_ += 2;\n', PROGRAM),
    ('A5: discarded record not counted', ENGINE, '            ++discarded_;\n', '', PROGRAM),
    ('A5: pressure without hysteresis', ENGINE, 'pending_ * 4 > config_.max_pending_records',
     'pending_ * 2 > config_.max_pending_records', PROGRAM),
    ('A5: pressure never ends', ENGINE, '        pressured_ = false;\n        const std::uint64_t now',
     '        const std::uint64_t now', PROGRAM),
    ('A5: oldest record is the newest batch', ENGINE, 'held_ != 0 ? held_oldest_ : first_queued_', 'first_queued_', PROGRAM),
    ('A5: minimum is the maximum', ENGINE, 'if (h.count == 0 || ns < least) least = ns;',
     'if (h.count == 0 || ns > least) least = ns;', PROGRAM),
    ('A5: queue wait ends at the write', ENGINE, 'progress_.queue_wait_min_ns, admitted, taken_',
     'progress_.queue_wait_min_ns, admitted, done', NATIVE_PROGRESS + 'test_the_stage_minimum_is_measured_or_absent'),
    # Progress read without the lock is a data race: a control of the thread sanitizer run.
    ('Python A5: refusal after close not counted', PYTHON, '                self._refused_closed += 1\n', '',
     PY_PROGRESS + 'test_overload_is_counted_once_and_ends_visibly'),
    ('Python A5: negative stage recorded as zero', PYTHON,
     '            self._clock_anomalies += 1\n            return\n', '            ns = 0\n',
     PY_PROGRESS + 'test_a_negative_stage_is_counted_and_never_recorded'),
    ('Python A5: durable before the sync', PYTHON, "durable=None if self._durable_ns is None else self._flushed_records",
     'durable=self._flushed_records', PY_PROGRESS + 'test_without_fsync_nothing_is_called_durable'),
    ('Python A5: buffered records called flushed', PYTHON,
     '            self._flushed_records = self._written\n            for admitted', '            self._flushed_records = '
     'self._admitted\n            for admitted', PY_PROGRESS + 'test_snapshots_stay_coherent_while_records_flow'),
    ('Python A5: discarded record not counted', PYTHON, '            self._discarded += 1\n', '            pass\n',
     PY_PROGRESS + 'test_a_cancel_counts_what_it_discards'),
    ('Python A5: pressure never ends', PYTHON, '            self._pressured = False\n            self._pressure_total',
     '            self._pressure_total', PY_PROGRESS + 'test_overload_is_counted_once_and_ends_visibly'),
    ('A5: stage starts at the wrong clock reading', OBSERVATION, '                start = end\n', '',
     OBSERVED + 'StageTimesTests.test_each_boundary_belongs_to_its_stage'),
    ('A5: missing time counted as zero', OBSERVATION, '                    stage[4] += 1\n',
     '                    stage[0] += 1\n', OBSERVED + 'StageTimesTests.test_missing_is_not_zero'),
    ('A5: negative time made positive', OBSERVATION, '                    self._anomalies += 1\n',
     '                    stage[0] += 1\n', OBSERVED + 'StageTimesTests.test_a_clock_that_goes_back_gives_no_duration'),
    ('A5: default sampling follows the batches', OBSERVATION, 'STAGE_SAMPLING = 17', 'STAGE_SAMPLING = 16',
     OBSERVED + 'StageTimesTests.test_the_default_sampling_visits_every_place_in_a_batch'),
    ('A5: sampling reported but not applied', OBSERVATION, '        if not self.every or self._offered % self.every:',
     '        if not self.every:', OBSERVED + 'StageTimesTests.test_sampling_is_fixed_and_reported'),
    ('A5: percentile from too few samples', OBSERVATION, '        if count >= needed:', '        if count:',
     OBSERVED + 'StageTimesTests.test_too_few_samples_have_no_percentile'),
    ('A5: epoch history without a bound', OBSERVATION, 'deque(maxlen=EPOCH_HISTORY)', 'deque()',
     OBSERVED + 'EpochTests.test_the_history_is_bounded_and_the_sum_still_exact'),
    ('A5: epoch inherits earlier counts', OBSERVATION, 'totals[name] - base.get(name, 0) for name', 'totals[name] for name',
     OBSERVED + 'EpochTests.test_epochs_and_the_time_between_them_divide_the_totals'),
    ('A5: ended epoch stays open', OBSERVATION, '            self._open = None\n            self._ended',
     '            self._ended', OBSERVED + 'EpochTests.test_repeated_ends_and_begins_count_once'),
    ('A5: renewal keeps its epoch', TRANSPORT, "            self._end_epoch('idle_renewal')\n", '',
     OBSERVED + 'RenewalTests.test_an_idle_renewal_is_a_new_epoch_with_a_new_nonce'),
    ('A5: epoch begins after a stop', TRANSPORT, 'if self.epochs is not None and not self.stop.is_set():',
     'if self.epochs is not None:', OBSERVED + 'RenewalTests.test_a_stop_during_the_renewal_begins_no_epoch'),
    ('A5: fatal failure ends its epoch as a stop', TRANSPORT, '            self._end_epoch("failure")\n', '',
     OBSERVED + 'WorkerEpochTests.test_a_fatal_error_ends_the_epoch_as_a_failure'),
    ('A5: stop reported as a link failure', TRANSPORT, '"stopped" if self.stop.is_set() else', '"failure" if self.stop.is_set() else',
     OBSERVED + 'WorkerEpochTests.test_an_error_after_the_stop_ends_the_epoch_as_stopped'),
    ('A5: interrupt raised inside the SDK', RESEARCH_CLI, '        stop.set()\n    signal.signal',
     '        raise KeyboardInterrupt\n    signal.signal', INTERRUPT + 'test_the_first_interrupt_is_not_raised_inside_the_sdk'),
    ('A5: second interrupt raised inside the SDK', RESEARCH_CLI, '        stop.set()\n    signal.signal',
     '        if stop.is_set():\n            raise KeyboardInterrupt\n        stop.set()\n    signal.signal',
     INTERRUPT + 'test_repeated_interrupts_are_not_raised_inside_the_sdk'),
    ('A5: stop request waits for a lock', RESEARCH_CLI, '        stop = _StopRequest()\n', '        stop = threading.Event()\n',
     INTERRUPT + 'test_an_interrupt_inside_the_handler_of_another_does_not_hang'),
    ('A5: interrupt during the opening leaves a file', RESEARCH_CLI, '        if recording and not cancelled.is_set():',
     '        if recording:', INTERRUPT + 'test_the_first_interrupt_is_not_raised_inside_the_sdk'),
    ('A5: late interrupt not reported', RESEARCH_CLI, '        if stop.is_set():  #', '        if False:  #',
     INTERRUPT + 'test_an_interrupt_after_the_acquisition_is_reported'),
    ('A5: configuration read without a way out', RESEARCH_CLI,
     "        config = _acquisition_config(args, command == 'capture')\n        with _interrupts_ask_for_a_stop(stop):\n",
     "        with _interrupts_ask_for_a_stop(stop):\n            config = _acquisition_config(args, command == 'capture')\n",
     INTERRUPT + 'test_an_interrupt_ends_a_configuration_that_never_arrives'),
    ('A5: refused sample has an admission time', SESSION,
     '                if capture._offer_sample(row, source_kind, self._generation):\n                    accepted_ns',
     '                capture._offer_sample(row, source_kind, self._generation)\n                if True:\n'
     '                    accepted_ns', OBSERVED + 'BufferAccounting.test_a_refused_offer_has_no_admission_time'),
    ('A5: refusal of a closed buffer not counted', SESSION, '                self.refused += 1\n', '',
     OBSERVED + 'BufferAccounting.test_a_sample_after_close_is_counted_as_refused'),
    ('SHA-256: portable schedule wrong', SHA, 'std::rotr(y, 19) ^ (y >> 10)', 'std::rotr(y, 19) ^ (y >> 11)', PROGRAM),
    ('SHA-256: padding limit wrong', SHA, 'if (used_ > 56) {', 'if (used_ > 64) {', PROGRAM),
)
# These change only the path that needs the x86 SHA extensions, so elsewhere no test can notice them.
ACCELERATED_DEFECTS = (
    ('SHA-256: accelerated schedule wrong', SHA, '_mm_alignr_epi8(last, w[(group + 2) % 4], 4)',
     '_mm_alignr_epi8(last, w[(group + 2) % 4], 8)', PROGRAM),
    ('SHA-256: accelerated state order wrong', SHA, '_mm_alignr_epi8(dchg, feba, 8)', '_mm_alignr_epi8(feba, dchg, 8)', PROGRAM),
    ('SHA-256: portable path cannot be forced', SHA, 'accelerated_(accelerate && sha256_accelerated())',
     'accelerated_(accelerate || sha256_accelerated())', PROGRAM),
)


def compiler():
    """The compiler that native/build.py and the test fixtures use: $CXX, or g++."""
    return shlex.split(os.environ.get('CXX', 'g++'))


def tests(root, names, env=None, timeout=900):
    # A name that starts with a module ("test_...") is taken as it is; others are in test_capture_engines.
    command = [sys.executable, '-B', '-m', 'unittest',
               *('tests.' + name if name.startswith('test_') else 'tests.test_capture_engines.' + name
                 for name in names)]
    return subprocess.run(command, cwd=root, env={**os.environ, **(env or {})}, capture_output=True, text=True,
                          timeout=timeout)


def defects(results):
    cpuinfo = Path('/proc/cpuinfo')
    accelerated = cpuinfo.exists() and ' sha_ni' in cpuinfo.read_text()
    chosen = [defect for defect in DEFECTS + (ACCELERATED_DEFECTS if accelerated else ()) if SELECTED in defect[0]]
    results['defects_not_applicable'] = [] if accelerated else [defect[0] for defect in ACCELERATED_DEFECTS]
    if not accelerated:
        print('not applicable (no SHA instructions):', results['defects_not_applicable'], flush=True)
    if not chosen:
        raise SystemExit(f'No planted defect name contains {SELECTED!r}')
    results['defects_selected'] = SELECTED or 'all'
    def copy(tmp):
        for name in ('pi', 'native', 'tests'):
            shutil.copytree(ROOT / name, tmp / name, ignore=shutil.ignore_patterns('__pycache__', '*.so'))
    with tempfile.TemporaryDirectory() as tmp:
        copy(Path(tmp))
        clean = tests(tmp, sorted({defect[4] for defect in chosen}))
    results['unchanged_source_passes'] = clean.returncode == 0
    if clean.returncode:
        print(clean.stderr)
    # Every copy builds the engine it tests; a library from outside would hide the defect.
    outside = [name for name in ('PB_TEST_CAPTURE_LIBRARY', 'PB_TEST_DATAPLANE_LIBRARY') if os.environ.get(name)]
    if outside:
        raise SystemExit(f'{outside} would replace the engine under test')

    def one(chosen_defect):
        name, file, original, defect, test = chosen_defect
        with tempfile.TemporaryDirectory() as tmp:
            copy(Path(tmp))
            path = Path(tmp, file)
            text = path.read_text()
            if text.count(original) != 1:
                raise SystemExit(f'The text for "{name}" no longer occurs exactly once')
            path.write_text(text.replace(original, defect))
            result = tests(tmp, [test])
        # A build error, or a test that did not load, would prove nothing about the test.
        detected = result.returncode != 0 and not any(
            word in result.stderr for word in ('CalledProcessError', 'Failed to import test module', '_FailedTest'))
        evidence = [line for word in ('check failed', 'Error: ', 'Fatal Python error')
                    for line in result.stderr.splitlines() if word in line]
        print('detected' if detected else 'MISSED', '-', name, evidence[:1], flush=True)
        return dict(defect=name, test=test, detected=detected, exit=result.returncode, evidence=evidence[:1])
    with ThreadPoolExecutor(JOBS) as pool:
        results['defects'] = list(pool.map(one, chosen))
    return results['unchanged_source_passes'] and all(item['detected'] for item in results['defects'])


def sanitizers(results):
    sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
    import capture_native_fixture as fixture
    if 'clang' in compiler()[0]:  # The Python contract preloads GCC's runtimes.
        raise SystemExit('The sanitizer runs of the capture engine need g++; unset CXX')
    # Each planted defect runs in its own copy; every one must be reported. The second
    # thread control removes the lock from the wake statistics reader (M14, V8.5).
    controls = {'address,undefined': [('    delete engine;\n', '    delete engine;\n    if (engine->complete_) return 1;\n')],
                'thread': [('    void status(pb_status& out) noexcept {\n        const std::lock_guard lock(mutex_);\n',
                            '    void status(pb_status& out) noexcept {\n'),
                           ('    void wake_stats(pb_wake_stats& out) noexcept {\n        const std::lock_guard lock(mutex_);\n',
                            '    void wake_stats(pb_wake_stats& out) noexcept {\n'),
                           ('    void progress(pb_progress& out) noexcept {\n        const std::lock_guard lock(mutex_);\n',
                            '    void progress(pb_progress& out) noexcept {\n')]}

    def one(sanitize, runtime, marker):
        env = dict(ASAN_OPTIONS='detect_leaks=1:halt_on_error=1', TSAN_OPTIONS='halt_on_error=1',
                   UBSAN_OPTIONS='halt_on_error=1:print_stacktrace=1')
        with tempfile.TemporaryDirectory() as name:
            tmp = Path(name)
            program = fixture.run_check(fixture.build_check(tmp / 'check', sanitize=sanitize), tmp / 'files',
                                        {**os.environ, **env})
            library = fixture.builder().build(tmp, sanitize=sanitize)
            preload = subprocess.run([*compiler(), f'-print-file-name={runtime}'], capture_output=True, text=True,
                                     check=True).stdout.strip()
            # CPython itself keeps allocations until exit, so leaks are checked by the program above.
            contract = tests(ROOT, ['NativeEngineTests', 'NativeImmediateEngineTests', 'NativeBatch64EngineTests',
                                    'NativeAdaptiveEngineTests',
                                    'DifferentialTests', 'test_capture_wake_policy.NativeWakeTests',
                                    'test_capture_stage_timing.NativeStageTests',
                                    'test_capture_progress.NativeProgressTests'], {
                **env, 'ASAN_OPTIONS': 'detect_leaks=0:halt_on_error=1', 'LD_PRELOAD': preload,
                'PB_TEST_CAPTURE_LIBRARY': str(library)})
            reported, missed = [], []
            for number, (before, after) in enumerate(controls[sanitize]):
                copy = tmp / f'native-{number}'
                shutil.copytree(ROOT / 'native', copy)
                source = copy / Path(ENGINE).name
                text = source.read_text()
                assert text.count(before) == 1
                source.write_text(text.replace(before, after))
                control = fixture.run_check(
                    fixture.build_check(tmp / f'control-{number}', sanitize=sanitize, source=copy),
                    tmp / f'control-files-{number}', {**os.environ, **env})
                reported.append(control.returncode != 0 and marker in control.stderr)
                if not reported[-1]:  # Without its output nobody can tell a missed defect from a run that broke.
                    missed.append(dict(control=number, exit=control.returncode, output=control.stdout[-1000:],
                                       errors=control.stderr[:4000]))
        item = dict(sanitizer=sanitize, program_passes=program.returncode == 0, contract_passes=contract.returncode == 0,
                    contract_summary=contract.stderr.strip().splitlines()[-3:], planted_defect=marker,
                    planted_defects=len(reported), planted_defects_reported=reported,
                    planted_defect_reported=all(reported), missed=missed)
        for result in (program, contract):
            if result.returncode:
                print(result.stdout[-2000:], result.stderr[-6000:])
        print(json.dumps(item), flush=True)
        return item
    with ThreadPoolExecutor(2) as pool:  # Side by side: each spends most of its time waiting in its contract.
        results['sanitizers'] = list(pool.map(one, ('address,undefined', 'thread'), ('libasan.so', 'libtsan.so'),
                                              ('heap-use-after-free', 'data race')))
    return all(item['program_passes'] and item['contract_passes'] and item['planted_defect_reported']
               for item in results['sanitizers'])


def coverage(results):
    """Lines and branches of the engine reached by the C++ check and the Python tests."""
    sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
    import capture_native_fixture as fixture
    results['coverage_compiler'] = 'g++'  # gcov reads GCC's format only, whatever $CXX is.
    with tempfile.TemporaryDirectory() as name:
        tmp = Path(name)
        flags = ['-std=c++20', '-O0', '--coverage', '-pthread', '-fPIC', '-I' + str(ROOT / 'native')]
        data = []
        for label, source, extra in (
                ('library', ROOT / ENGINE, ['-shared']),
                ('program', ROOT / 'tests/native/capture_engine_check.cpp',
                 ['-static-libstdc++', *(f'-Wl,--wrap={call}' for call in fixture.WRAPPED_CALLS)])):
            (tmp / label).mkdir()
            subprocess.run(['g++', *flags, '-c', str(source), '-o', f'{label}/unit.o'], cwd=tmp, check=True)
            subprocess.run(['g++', *flags, f'{label}/unit.o', *extra, '-o', f'{label}/output'], cwd=tmp, check=True)
        program = fixture.run_check(tmp / 'program/output', tmp / 'files')
        contract = tests(ROOT, ['NativeEngineTests', 'DifferentialTests'],
                         {'PB_TEST_CAPTURE_LIBRARY': str(tmp / 'library/output')})
        lines, branches = {}, {}
        for label in ('library', 'program'):
            output = subprocess.run(['gcov', '-b', '-c', '--json-format', '--stdout', 'unit.o'], cwd=tmp / label, check=True,
                                    capture_output=True, text=True).stdout
            data += [file for text in output.splitlines() for file in json.loads(text)['files']]
        for file in data:
            base = Path(file['file']).name
            if base not in ('capture_engine.cpp', 'json.h', 'sha256.h'):
                continue
            for line in file['lines']:
                key = base, line['line_number']
                lines[key] = lines.get(key, 0) + line['count']
                for number, branch in enumerate(line['branches']):
                    if not branch['throw']:  # Exception edges the compiler adds to ordinary calls.
                        branches[key + (number,)] = branches.get(key + (number,), 0) + branch['count']
    missed = sorted('%s:%d' % key for key, count in lines.items() if not count)
    results['coverage'] = item = dict(
        program_passes=program.returncode == 0, contract_passes=contract.returncode == 0,
        lines=len(lines), lines_reached=len(lines) - len(missed), missed_lines=missed, branches=len(branches),
        branches_reached=sum(map(bool, branches.values())),
        missed_branches=sorted({'%s:%d' % key[:2] for key, count in branches.items() if not count}))
    print(json.dumps(item), flush=True)
    return item['program_passes'] and item['contract_passes']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--only', choices=('sanitizers', 'defects', 'coverage'))
    parser.add_argument('--select', default='', help='with --only defects: only defects whose name contains this')
    parser.add_argument('--jobs', type=int, default=1, help='planted defects tested side by side')
    args = parser.parse_args()
    global SELECTED, JOBS
    SELECTED, JOBS = args.select, max(1, args.jobs)
    started = time.monotonic()
    results = dict(python=platform.python_version(), platform=platform.platform(),
                   compiler=subprocess.run([*compiler(), '--version'], capture_output=True, text=True,
                                           check=True).stdout.splitlines()[0])
    passed = [run(results) for run in (sanitizers, defects, coverage) if args.only in (None, run.__name__)]
    results.update(passed=all(passed), seconds=round(time.monotonic() - started))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(results, indent=2) + '\n')
    raise SystemExit(not all(passed))


if __name__ == '__main__':
    main()
