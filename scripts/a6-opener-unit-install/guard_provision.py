"""Create only the persistent guard directory and its lock from the exact installer."""
import os,stat

def need(ok,code):
    if not ok:raise ValueError(code)

def _assert_dir(s,mode=None):
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and s.st_gid==0 and not s.st_mode&0o022
         and (mode is None or stat.S_IMODE(s.st_mode)==mode),"official-guard-directory-untrusted")

def provision_guard_under(parent_fd):
    # The production caller opens the root-owned /var/lib/odisseu-a6 using openat,
    # the rehearsal supplies a different protected root. Nothing selects a
    # filesystem path from an operator request.
    _assert_dir(os.fstat(parent_fd))
    concept="announcer-guard"
    try:
        os.mkdir(concept,0o755,dir_fd=parent_fd);os.fsync(parent_fd)
    except FileExistsError:
        pass
    gd=os.open(concept,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_DIRECTORY,dir_fd=parent_fd)
    try:
        _assert_dir(os.fstat(gd),0o755)
        name="announcer-resume.lock"
        try:
            fd=os.open(name,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_CLOEXEC|os.O_NOFOLLOW,0o644,dir_fd=gd)
        except FileExistsError:
            fd=os.open(name,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=gd)
        else:
            try:os.fchmod(fd,0o644);os.fsync(fd)
            finally:os.fsync(gd)
        try:
            st=os.fstat(fd);active=os.stat(name,dir_fd=gd,follow_symlinks=False)
            need(stat.S_ISREG(st.st_mode) and st.st_uid==st.st_gid==0 and st.st_nlink==1
                 and stat.S_IMODE(st.st_mode)==0o644 and (st.st_dev,st.st_ino)==(active.st_dev,active.st_ino),
                 "official-guard-lock-untrusted")
        finally:os.close(fd)
        # Installation never originates readiness or changes recovery state. Their
        # content is validated by the later signed maintenance entry only.
        return "guard-directory-and-lock-ready"
    finally:os.close(gd)

def official_provision():
    need(os.geteuid()==0,"official-guard-root-required")
    base=os.open("/",os.O_RDONLY|os.O_CLOEXEC|os.O_DIRECTORY)
    try:
        for part in ("var","lib","odisseu-a6"):
            nxt=os.open(part,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_DIRECTORY,dir_fd=base)
            os.close(base);base=nxt
            _assert_dir(os.fstat(base))
        return provision_guard_under(base)
    finally:os.close(base)
