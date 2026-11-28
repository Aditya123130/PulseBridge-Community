"""Deterministic protocol recovery, output ownership and simulator qualification."""
from collections import deque
import binascii
import io
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from pi.app import arguments
from pi.engine import State, Analyzer
from pi import transport, protocol, simulator, legacy


class WorkerCases(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.args=arguments(["--quiet","--log","off","--rate","0","--warmup-rate","0"])
        self.args.run_dir=Path(self.temp.name)
        self.state,self.stop=State(),threading.Event()
        self.worker=transport.SerialWorker(self.state,self.args,self.stop)
        self.addCleanup(self.worker.close_outputs)

    def frame(self,nonce=None,boot="53494D33",seq=1):
        return protocol.encode(f"D,3,{self.worker.nonce if nonce is None else nonce:08X},1,{boot},{seq},42,0,250,1,0")

    def link(self,chunks):
        outer=self
        class Link:
            source_kind="custom"
            def __init__(self):self.chunks=deque(chunks)
            def open(self,stop):pass
            def close(self):pass
            def configure(self,baud):self.baud=baud
            def reset_input(self):self.reset=True
            def write(self,data,timeout,stop):return len(data)
            def read(self,maximum,timeout,stop):
                if self.chunks:return self.chunks.popleft()
                outer.stop.set();return b""
        return Link()

    def row(self):
        p=protocol.parse_response(self.frame())
        p.update(self.worker.analyzer.process(p["symbol"],p["movement_pct"]))
        p.update(index=1,latency_us=30.,analysis_us=1.,z=None)
        return p

    def test_discovery_ambiguity_alias_deduplication_and_metadata(self):
        with patch.object(transport,"ports",return_value=[dict(device="/dev/ttyUSB0"),dict(device="/dev/ttyACM0")]),patch.object(transport.glob,"glob",return_value=[]):
            with self.assertRaisesRegex(ValueError,"Several USB"):transport.choose_port("auto")
        with patch.object(transport,"ports",return_value=[dict(device="/dev/ttyUSB0")]),patch.object(transport.glob,"glob",return_value=["/dev/serial/by-id/one"]),patch.object(transport.os.path,"realpath",return_value="/dev/ttyUSB0"):
            self.assertEqual(transport.choose_port("auto"),"/dev/serial/by-id/one")
        with patch.object(transport.list_ports,"comports",return_value=[SimpleNamespace(device="port",description="fixture",hwid="ID")]):
            self.assertEqual(transport.ports(),[dict(device="port",description="fixture",hwid="ID")])

    def test_regular_file_port_is_rejected(self):
        with patch.object(transport.os,"stat",return_value=SimpleNamespace(st_mode=0o100644)):
            with self.assertRaisesRegex(ValueError,"character device"):transport.choose_port("/dev/not-a-device")

    def test_failed_serial_open_closes_allocated_handle(self):
        closed=[]
        class Serial:
            def __init__(self,**kw):pass
            def open(self):raise PermissionError("denied")
            def close(self):closed.append(True)
        with patch.object(transport.serial,"Serial",Serial):
            with self.assertRaisesRegex(PermissionError,"denied"):transport.open_connection("/dev/fake",.1)
        self.assertEqual(closed,[True])

    def test_invalid_read_results_and_eof_are_rejected(self):
        for value in ("bad",b"x"*(protocol.MAX_READ+1)):
            with self.subTest(value=type(value)):
                with self.assertRaisesRegex(OSError,"invalid read"):self.worker._read(self.link([value]),.1)
        link=SimpleNamespace(fileno=lambda:4,in_waiting=0,read=lambda n:b"")
        with patch.object(transport.select,"select",return_value=([4],[],[])):
            with self.assertRaisesRegex(transport.serial.SerialException,"closed"):self.worker._read(link,.1)

    def test_bad_ack_then_binary_ack_updates_boot_and_reset(self):
        self.args.baud=460800;self.worker.binary=True;self.worker.boot="00000001"
        link=self.link([b"bad\n"+protocol.encode(f"A,3,{self.worker.nonce:08X},B,460800,53494D33,1")])
        self.worker.negotiate(link)
        self.assertEqual(self.worker.expected_boot,"53494D33")
        self.assertEqual(self.state.resets,1)
        self.assertEqual(link.baud,460800)
        self.assertTrue(link.reset)

    def test_stale_boot_request_and_duplicate_are_rejected_before_valid_sample(self):
        self.worker.expected_boot="53494D33";self.worker.boot="53494D33";self.worker.sequence=1
        row=self.worker.exchange(self.link([self.frame(nonce=(self.worker.nonce+1)&0xffffffff),self.frame(boot="00000002"),self.frame(seq=1),self.frame(seq=3)]))
        self.assertEqual(row["sequence"],3)
        self.assertEqual(self.state.errors["stale_replies"],2)
        self.assertEqual(self.state.errors["duplicate_sequences"],1)
        self.assertEqual(self.state.sequence_gaps,1)

    def test_unbound_new_boot_is_reset_and_bad_ascii_is_rejected(self):
        self.worker.boot="00000001"
        row=self.worker.exchange(self.link([b"x"*161+b"\n#comment\nbad\n",self.frame()]))
        self.assertEqual(row["boot_id"],"53494D33")
        self.assertEqual(self.state.resets,1)
        self.assertGreaterEqual(self.state.errors["format_errors"],2)

    def test_binary_bad_crc_then_valid_frame(self):
        self.worker.binary=True
        raw=protocol.RESPONSE.pack(b"PB",3,2,self.worker.nonce,1,0x53494D33,2,42,250,0,1,0)
        good=raw+binascii.crc_hqx(raw,0xffff).to_bytes(2,"little")
        bad=good[:-1]+bytes([good[-1]^1])
        row=self.worker.exchange(self.link([bad+good]))
        self.assertEqual(row["sequence"],2)
        self.assertGreaterEqual(self.state.errors["crc_errors"],1)

    def test_incomplete_legacy_writes_are_failures(self):
        class Partial:
            def write(self,data):return 0
        with self.assertRaisesRegex(transport.serial.SerialException,"Incomplete handshake"):self.worker.negotiate(Partial())
        with self.assertRaisesRegex(transport.serial.SerialException,"Incomplete serial"):self.worker.exchange(Partial())

    def test_handshake_and_response_deadlines_report_failure(self):
        ticks=iter([0,.1,.2,2])
        with patch.object(transport.time,"monotonic",side_effect=lambda:next(ticks)),patch.object(self.worker,"_read",return_value=b""):
            with self.assertRaisesRegex(transport.serial.SerialException,"handshake failed"):self.worker.negotiate(self.link([]))
        self.assertEqual(self.state.errors["handshake_errors"],1)
        ticks=iter([0,0,.1,1])
        with patch.object(transport.time,"monotonic",side_effect=lambda:next(ticks)),patch.object(self.worker,"_read",return_value=b""):
            self.worker._last_read_duration_ns=0
            self.assertIsNone(self.worker.exchange(self.link([])))
        self.assertEqual(self.state.errors["timeouts"],1)
        self.assertEqual(self.state.protocol_resets,1)

    def test_idle_recovery_cancellation_returns_no_sample(self):
        self.worker.last_exchange=0;self.stop.set()
        self.assertIsNone(self.worker.exchange(self.link([])))

    def test_summary_log_and_output_drain_accounting(self):
        self.args.log="all";self.args.terminal="summary";self.worker.console_ok=True
        self.worker.output(self.row());self.worker.output_done.set()
        out=io.StringIO()
        with patch("builtins.print",side_effect=lambda *a,**kw:out.write(" ".join(map(str,a)))):self.worker._consume_output()
        self.assertIn("[LIVE]",out.getvalue())
        self.assertEqual(self.state.log_written,1);self.assertEqual(self.state.output_written,1)
        self.assertEqual(self.worker.output_queue.unfinished_tasks,0)

    def test_console_and_event_write_failure_report_drops(self):
        self.worker.console_ok=True;self.args.terminal="all"
        self.worker.output(self.row());self.worker.enqueue_event("test","message",printing=True)
        self.worker.output_done.set()
        with patch("builtins.print",side_effect=BrokenPipeError("closed")):self.worker._consume_output()
        self.assertEqual(self.state.event_dropped,1);self.assertEqual(self.state.output_dropped,1)
        self.assertFalse(self.worker.console_ok)

    def test_log_failure_is_not_counted_as_success(self):
        self.args.log="all";self.worker.output(self.row());self.worker.output_done.set()
        with patch.object(self.worker.logger,"info",side_effect=lambda message:self.worker.log_handler.handleError(None)):
            self.worker._consume_output()
        self.assertEqual(self.state.log_written,0);self.assertEqual(self.state.log_dropped,1)
        self.assertIn("Evidence log",self.state.log_warning)

    def test_consumer_primary_failure_and_secondary_cleanup_are_separate(self):
        primary=RuntimeError("consume");cleanup=OSError("close")
        with patch.object(self.worker,"_consume_output",side_effect=primary),patch.object(self.worker,"close_outputs",side_effect=cleanup):
            self.worker.consume_output()
        self.assertIs(self.worker.failure,primary);self.assertEqual(self.worker.cleanup_errors,[cleanup])
        self.assertTrue(self.stop.is_set())

    def test_background_cpu_failure_is_telemetry_and_replacement_sink_survives(self):
        self.args.background_cpus=[0];self.worker.output_done.set()
        with patch.object(transport.os,"sched_setaffinity",side_effect=OSError("unsupported")):self.worker._consume_output()
        self.assertIn("housekeeping",self.state.log_warning)
        replacement=lambda *a:None;self.state.event_sink=replacement
        self.worker.close_outputs();self.assertIs(self.state.event_sink,replacement)


    def test_legacy2_worker_negotiation_filters_invalid_responses(self):
        self.worker.protocol="legacy2";self.worker.binary=True;self.args.baud=460800
        nonce=self.worker.nonce
        bad_utf=b"\xff,2,00000000,460800,00000001"
        raw=bad_utf+f"*{binascii.crc_hqx(bad_utf,0xffff):04X}\n".encode()
        chunks=deque([b"bad\n"+legacy.encode("A,2,FFFFFFFF,460800,00000001")+
                      legacy.encode(f"A,2,{nonce:08X},460800,short")+
                      legacy.encode(f"A,2,{nonce:08X},460800,GGGGGGGG")+raw+
                      legacy.encode(f"A,2,{nonce:08X},460800,00000001")])
        class Serial:
            in_waiting=4096
            def __init__(self):self.was_reset=False
            def write(self,data):return len(data)
            def fileno(self):return 3
            def read(self,n):return chunks.popleft()
            def reset_input_buffer(self):self.was_reset=True
        link=Serial()
        with patch.object(legacy.select,"select",side_effect=[([],[],[]),([3],[],[])]):
            self.worker.negotiate(link)
        self.assertEqual(link.baudrate,460800);self.assertTrue(link.was_reset)
        self.assertIsNotNone(self.worker.last_exchange)
        self.assertEqual(self.state.total,0)

    def test_legacy_negotiation_eof_and_cancelled_speed_change(self):
        class Serial:
            in_waiting=99
            def write(self,data):return len(data)
            def fileno(self):return 3
            def read(self,n):return b""
        with patch.object(legacy.select,"select",return_value=([3],[],[])):
            with self.assertRaisesRegex(legacy.serial.SerialException,"closed"):
                legacy.negotiate(self.worker,Serial())
        link=Serial()
        link.read=lambda n:legacy.encode(f"A,2,{self.worker.nonce:08X},115200,00000001")
        with patch.object(legacy.select,"select",return_value=([3],[],[])),patch.object(self.stop,"wait",return_value=True):
            legacy.negotiate(self.worker,link)
        self.assertEqual(link.baudrate,115200)
        self.assertEqual(self.state.total,0)

    def test_worker_reports_history_save_failure_separately(self):
        self.stop.set()
        with patch.object(self.worker.analyzer,"save",side_effect=OSError("history unavailable")):
            self.worker.run()
        self.assertIsNone(self.worker.failure)
        self.assertEqual(len(self.worker.cleanup_errors),1)
        self.assertIn("History could not",self.state.log_warning)
        self.assertTrue(self.worker.outputs_closed)

    def test_cancelled_negotiation_closes_owned_link(self):
        closed=[]
        link=self.link([])
        link.close=lambda:closed.append(True)
        self.worker.adapter_factory=lambda:link
        with patch.object(self.stop,"wait",return_value=False),patch.object(self.worker,"negotiate",side_effect=lambda conn:self.stop.set()):
            self.worker.run()
        self.assertEqual(closed,[True]);self.assertFalse(self.worker.ready.is_set())
        self.assertEqual(self.state.connections,0)

    def test_history_constructor_uses_supplied_analyzer(self):
        replacement=Analyzer()
        self.assertTrue(all(not window for window in replacement.windows.values()))
        # Supplied analyzer avoids loading a deliberately invalid path.
        directory=Path(self.temp.name)/"second";directory.mkdir()
        self.args.run_dir=directory;self.args.history=Path("/nonexistent/history")
        other=transport.SerialWorker(State(),self.args,threading.Event(),replacement)
        try:self.assertIs(other.analyzer,replacement)
        finally:other.close_outputs()


    def test_serial_open_preserves_primary_error_when_cleanup_also_fails(self):
        primary=PermissionError("original denied");secondary=OSError("secondary close")
        class Serial:
            def __init__(self,**kwargs):pass
            def open(self):raise primary
            def close(self):raise secondary
        with patch.object(transport.serial,"Serial",Serial):
            with self.assertRaises(PermissionError) as caught:
                transport.open_connection("/dev/fake",.1)
        self.assertIs(caught.exception,primary)
        self.assertEqual(caught.exception.cleanup_errors, (secondary,))

    def test_output_cleanup_failure_is_not_marked_complete_and_is_retryable(self):
        real=self.worker.event_file
        class FlakyFile:
            def __init__(self):self.calls=0
            def close(self):
                self.calls+=1
                if self.calls==1:raise OSError("transient close failure")
                real.close()
        flaky=FlakyFile();self.worker.event_file=flaky
        try:
            with self.assertRaisesRegex(OSError,"transient"):self.worker.close_outputs()
            self.assertFalse(self.worker.outputs_closed)
            self.worker.close_outputs()
            self.assertTrue(real.closed)
            self.assertTrue(self.worker.outputs_closed)
        finally:real.close()


    def test_state_add_and_snapshot_evict_out_of_window_samples(self):
        self.state.rates.extend([0,1])
        row=self.row()
        self.state.add(row,{symbol:0 for symbol in protocol.SYMBOLS})
        self.assertEqual(self.state.total,1)
        self.assertEqual(len(self.state.rates),1)
        self.state.rates.extendleft([0,1])
        snapshot=self.state.snapshot()
        self.assertEqual(snapshot["total"],1)
        self.assertEqual(len(self.state.rates),1)
        self.assertEqual(snapshot["latency"]["avg"],30)

    def test_health_reports_current_throttling_and_temperature(self):
        def wait(timeout):self.stop.set();return True
        with patch.object(transport.subprocess,"run",return_value=SimpleNamespace(stdout="throttled=0xE")),patch("builtins.open",return_value=io.StringIO("42000")),patch.object(self.stop,"wait",side_effect=wait):
            transport.health_loop(self.state,self.stop)
        self.assertEqual(self.state.health["power"],"THROTTLING NOW")
        self.assertEqual(self.state.health["temperature_c"],42.)
        self.assertEqual(len(self.state.health_samples),1)


    def test_initial_boot_wait_cancellation_closes_before_negotiation(self):
        closed=[]
        link=self.link([]);link.close=lambda:closed.append(True)
        self.worker.adapter_factory=lambda:link
        def cancel(timeout):self.stop.set();return True
        with patch.object(self.stop,"wait",side_effect=cancel):
            self.worker.run()
        self.assertEqual(closed,[True])
        self.assertFalse(self.worker.ready.is_set())
        self.assertEqual(self.state.requests,0)
        self.assertEqual(self.state.connections,0)

    def test_factory_returning_incomplete_contract_fails_and_closes_its_resource(self):
        closed=[]
        class Invalid:
            def close(self):closed.append(True)
        self.worker.adapter_factory=Invalid
        self.worker.run()
        self.assertIsInstance(self.worker.failure,TypeError)
        self.assertIn("required contract",str(self.worker.failure))
        self.assertEqual(closed,[True])
        self.assertEqual(self.state.total,0)

    def test_cleanup_only_failure_is_visible_as_worker_failure(self):
        failure=OSError("connection close failed")
        link=self.link([])
        link.close=lambda:(_ for _ in ()).throw(failure)
        self.worker.adapter_factory=lambda:link
        def cancel(timeout):self.stop.set();return True
        with patch.object(self.stop,"wait",side_effect=cancel):
            self.worker.run()
        self.assertIs(self.worker.failure,failure)
        self.assertIn(failure,self.worker.cleanup_errors)
        self.assertFalse(self.worker.ready.is_set())


class SimulatorCases(unittest.TestCase):
    def setUp(self):
        self.fixture=simulator.ProtocolSimulator(threading.Event())
        self.addCleanup(self.fixture.close)

    def test_invalid_handshakes_and_polls_do_not_activate_fixture(self):
        for body in ("H,3,broken,A,115200,0","H,3,00000001,C,115200,0","H,3,00000001,A,460800,0","P,3,broken,1"):
            self.assertEqual(self.fixture.text(protocol.encode(body)),b"")
        self.assertFalse(self.fixture.active)
        with self.assertRaises(ValueError):simulator.ProtocolSimulator(threading.Event(),6)

    def test_duplicate_out_of_order_and_wrong_nonce_preserve_sequence(self):
        self.fixture.text(protocol.encode("H,3,00000001,A,115200,0"))
        first=self.fixture.reply(1,4)
        self.assertEqual(self.fixture.reply(1,4),first)
        self.assertEqual(self.fixture.reply(1,3),b"")
        self.assertEqual(self.fixture.reply(2,5),b"")
        self.assertEqual(self.fixture.seq,1)

    def test_partial_output_handles_would_block_and_zero_progress(self):
        result=bytearray();calls=[0]
        def write(fd,data):
            calls[0]+=1
            if calls[0]==1:raise BlockingIOError()
            n=min(2,len(data));result.extend(data[:n]);return n
        with patch.object(simulator.select,"select",return_value=([],[self.fixture.master],[])),patch.object(simulator.os,"write",side_effect=write):
            self.fixture.write_output(b"hello")
        self.assertEqual(result,b"hello")
        with patch.object(simulator.select,"select",return_value=([],[self.fixture.master],[])),patch.object(simulator.os,"write",return_value=0):
            self.fixture.write_output(b"discard")
        self.fixture.stop.set();self.fixture.write_output(b"cancelled")
        self.assertEqual(result,b"hello")

    def test_read_would_block_retries_and_endpoint_close_terminates(self):
        with patch.object(simulator.select,"select",return_value=([self.fixture.master],[],[])),patch.object(simulator.os,"read",side_effect=[BlockingIOError(),OSError("closed")]):
            self.fixture.run()
        self.assertFalse(self.fixture.active)


    def test_invalid_raw_or_unknown_text_is_ignored(self):
        self.assertEqual(self.fixture.text(b"not-a-frame"),b"")
        self.assertEqual(self.fixture.text(protocol.encode("Q,3,1")),b"")

    def test_run_resynchronizes_bad_binary_request_then_replies(self):
        self.fixture.text(protocol.encode("H,3,00000001,B,460800,0"))
        request=protocol.binary_request(1,1)
        output=[]
        with patch.object(simulator.select,"select",return_value=([self.fixture.master],[],[])),patch.object(simulator.os,"read",side_effect=[b"x"+request,OSError("closed")]),patch.object(self.fixture,"write_output",side_effect=output.append):
            self.fixture.run()
        self.assertEqual(len(output),1)
        packet=protocol.parse_binary(output[0])
        self.assertEqual(packet["nonce"],1);self.assertEqual(packet["request_id"],1)

    def test_idle_expiry_drops_binary_session_before_read(self):
        self.fixture.active=True;self.fixture.binary=True;self.fixture.last=0
        with patch.object(simulator.time,"monotonic",return_value=3),patch.object(simulator.select,"select",return_value=([self.fixture.master],[],[])),patch.object(simulator.os,"read",side_effect=OSError("closed")):
            self.fixture.run()
        self.assertFalse(self.fixture.active);self.assertFalse(self.fixture.binary)

    def test_write_readiness_retry_then_endpoint_error_is_bounded(self):
        with patch.object(simulator.select,"select",side_effect=[([],[],[]),([],[self.fixture.master],[])]),patch.object(simulator.os,"write",side_effect=OSError("closed")):
            self.fixture.write_output(b"payload")
        self.assertFalse(self.fixture.closed)

    def test_close_timeout_keeps_descriptors_owned_until_retry(self):
        original=self.fixture.thread
        stuck=SimpleNamespace(ident=1,join=lambda timeout:None,is_alive=lambda:True)
        self.fixture.thread=stuck
        try:
            with self.assertRaisesRegex(TimeoutError,"did not stop"):self.fixture.close()
            self.assertFalse(self.fixture.closed)
        finally:self.fixture.thread=original


    def test_defensive_text_error_does_not_emit_a_reply(self):
        with patch.object(simulator.select,"select",return_value=([self.fixture.master],[],[])),patch.object(simulator.os,"read",side_effect=[b"malformed\n",OSError("closed")]),patch.object(self.fixture,"text",side_effect=IndexError("decoder defensive failure")):
            self.fixture.run()
        self.assertEqual(self.fixture.seq,0)
        self.assertFalse(self.fixture.active)


class AnalyzerCases(unittest.TestCase):
    def test_invalid_history_symbol_value_or_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"history.csv"
            symbol=protocol.SYMBOLS[0]
            for text in (f"symbol,movement_pct,source\nUNKNOWN,1,source\n",f"symbol,movement_pct,source\n{symbol},word,source\n",f"symbol,movement_pct,source\n{symbol},1,\n"):
                path.write_text(text)
                with self.assertRaises(ValueError):Analyzer(history=path)

    def test_rate_retention_and_stale_status(self):
        state=State();state.started=0;state.rates.extend([1,2,18]);state.last_mono=1;state.link="CONNECTED"
        with patch("pi.engine.time.monotonic",return_value=20):quick=state.quick();snapshot=state.snapshot()
        self.assertEqual(quick["throughput"],.1);self.assertEqual(snapshot["throughput"],0)
        self.assertEqual(snapshot["status"],"HARDWARE DISCONNECTED")
