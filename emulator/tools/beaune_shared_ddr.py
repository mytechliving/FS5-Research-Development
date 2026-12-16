"""Map the emulator's PCI DDR backing without constructing data or completions."""
import ctypes
import mmap
from pathlib import Path
import stat


class SharedBeauneDdr:
    SIZE = 0x20000000
    LOCAL_SIZE = 0x10000000
    IPL_OFFSET = 0x1fc00000

    def __init__(self, path, ipl, descriptor):
        self.path = Path(path)
        self.file = self.path.open('r+b', buffering=0)
        info = self.path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != self.SIZE:
            self.file.close()
            raise ValueError('shared Beaune DDR must be the 512MiB QEMU backing')
        self.mapping = mmap.mmap(self.file.fileno(), self.SIZE, access=mmap.ACCESS_WRITE)
        if (self.mapping[self.IPL_OFFSET:self.IPL_OFFSET+len(ipl)] != ipl or
                self.mapping[0x1fc05fd0:0x1fc05ff4] != descriptor):
            self.mapping.close()
            self.file.close()
            raise ValueError('shared DDR IPL/descriptor differ from the verified ARM upload')
        self.local = (ctypes.c_char * self.LOCAL_SIZE).from_buffer(self.mapping)
        self.ipl = (ctypes.c_char * 0x10000).from_buffer(self.mapping, self.IPL_OFFSET)

    def report(self):
        return dict(path=str(self.path),file_bytes=self.SIZE,local_bytes=self.LOCAL_SIZE,
                    ipl_offset=hex(self.IPL_OFFSET),shared=True,
                    limitations=['Shared bytes only; no pixel DMA, cache model, encoded results, or clock synchronization.',
                                 'Fresh machine only; native ownership across resets and external executable-code writes are unsupported.'])
