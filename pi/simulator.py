"""Explicit Linux PTY protocol fixture. Never selected by hardware mode.
Synthetic xorshift samples share the firmware's seeded generation contract.
Wall-clock timings here describe software processes, not USB or an ESP32.
"""
import binascii
import os
import pty
import select
import struct
import threading
import time
import tty
if __package__:
    from .protocol import REQUEST, RESPONSE, Lines, checked_fields, encode, u32
else:
    from protocol import REQUEST, RESPONSE, Lines, checked_fields, encode, u32

class ProtocolSimulator:
    def __init__(self, stop, board_profile=1):
        if board_profile not in range(1, 6):
            raise ValueError("board_profile must be 1..5")
        self.closed = False
        self._master_retired = self._slave_retired = False
        self.stop=stop;self.board=board_profile;self.master,self.slave=pty.openpty();tty.setraw(self.slave)
        os.set_blocking(self.master, False)
        self.active=False;self.binary=False;self.nonce=0;self.seq=0;self.rng=42;self.counts=[0]*6
        self.last=0;self.buffer=bytearray();self.lines=Lines();self.cache=b"";self.request=None
        self.thread=threading.Thread(target=self.run,daemon=True,name='SOFTWARE-protocol-fixture')
    def start(self):
        self.thread.start();return os.ttyname(self.slave)
    def random(self):
        x=self.rng;x^=(x<<13)&0xffffffff;x^=x>>17;x^=(x<<5)&0xffffffff
        self.rng=x&0xffffffff;return self.rng
    def reply(self,nonce,req):
        if not self.active or nonce!=self.nonce:return b''
        if self.request==req:
            self.last = time.monotonic()
            return self.cache
        if self.request is not None and (req-self.request)&0xffffffff>=0x80000000:return b''
        symbol=self.seq%6;self.seq=(self.seq+1)&0xffffffff;self.counts[symbol]+=1
        movement=self.random()%10001-5000+self.random()%10001-5000
        n=self.counts[symbol]
        if n%17==0:movement=(24000+self.random()%10001)*(-1 if (n//17)%2==0 else 1)
        stamp=int(time.monotonic()*1e6)&0xffffffff
        if self.binary:
            raw=RESPONSE.pack(b'PB',3,2,nonce,req,0x53494D33,self.seq,stamp,movement,symbol,1,0)
            out=raw+struct.pack('<H',binascii.crc_hqx(raw,0xffff))
        else:out=encode(f'D,3,{nonce:08X},{req},53494D33,{self.seq},{stamp},{symbol},{movement},1,0')
        self.request=req;self.cache=out;self.last=time.monotonic();return out
    def text(self,line):
        try:f=checked_fields(line)
        except ValueError:return b''
        if f[:2]==['H','3'] and len(f)==6 and not self.active:
            try:
                nonce, baud, seed = u32(f[2], 16), u32(f[4]), u32(f[5])
            except ValueError:
                return b''
            binary = f[3] == 'B'
            if f[3] not in ('A', 'B') or baud not in ((460800, 921600) if binary else (115200,)):
                return b''
            self.binary = binary
            self.nonce=nonce;self.rng=seed or 42;self.seq=0;self.counts=[0]*6
            self.request=None;self.cache=b"";self.active=True;self.last=time.monotonic()
            return encode(f'A,3,{self.nonce:08X},{f[3]},{baud},53494D33,{self.board}')
        if f[:2]==['P','3'] and len(f)==4:
            try:
                return self.reply(u32(f[2], 16), u32(f[3]))
            except ValueError:
                return b''
        return b''
    def write_output(self, output):
        """Honor partial writes and cancellation when the peer stops reading."""
        pending = memoryview(output)
        while pending and not self.stop.is_set():
            if not select.select([], [self.master], [], .05)[1]:
                continue
            try:
                count = os.write(self.master, pending)
            except BlockingIOError:
                continue
            except OSError:
                return
            if count <= 0:
                return
            pending = pending[count:]

    def run(self):
        while not self.stop.is_set():
            if self.active and time.monotonic()-self.last>2:
                self.active=False;self.binary=False;self.buffer.clear();self.lines=Lines()
            if not select.select([self.master],[],[],.05)[0]:continue
            try:chunk=os.read(self.master,4096)
            except BlockingIOError:continue
            except OSError:return
            output=b''
            if self.binary and self.active:
                self.buffer.extend(chunk)
                while len(self.buffer)>=14:
                    raw=bytes(self.buffer[:14])
                    if raw[:4]!=b'PB\x03\x01' or binascii.crc_hqx(raw[:12],0xffff)!=int.from_bytes(raw[12:],'little'):
                        del self.buffer[0];continue
                    del self.buffer[:14];_,_,_,nonce,req=REQUEST.unpack(raw[:12]);output+=self.reply(nonce,req)
            else:
                for line in self.lines.feed(chunk)[0]:
                    try:output+=self.text(line)
                    except (ValueError,IndexError):continue
            if output:
                self.write_output(output)
    def close(self):
        if self.closed:
            return
        self.stop.set()
        if self.thread.ident is not None:
            self.thread.join(1)
            if self.thread.is_alive():
                raise TimeoutError("Simulator did not stop")
        error = None
        for name in ('master', 'slave'):
            retired = '_' + name + '_retired'
            if not getattr(self, retired):
                # Linux releases a raw descriptor even when close reports EIO.
                # Keep public integer attributes, but never retry their numbers.
                setattr(self, retired, True)
                try:
                    os.close(getattr(self, name))
                except OSError as failure:
                    if error is None:
                        error = failure
        self.closed = True
        if error is not None:
            raise error
