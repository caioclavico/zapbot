"""Linux immutable-inode primitives, no path or mount selection."""
import array
import fcntl
import os

IMMUTABLE=0x10
_WORD=array.array("l",[0]).itemsize
_GET=(2<<30)|(_WORD<<16)|(ord("f")<<8)|1
_SET=(1<<30)|(_WORD<<16)|(ord("f")<<8)|2
FILE=os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK

def flags(fd,new=None):
    data=array.array("l",[0 if new is None else new])
    fcntl.ioctl(fd,_GET if new is None else _SET,data,True)
    return data[0]
def identity(fd):
    s=os.fstat(fd)
    return s.st_dev,s.st_ino
