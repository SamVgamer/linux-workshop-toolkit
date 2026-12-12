"""Verified, non-overwriting file operations shared by the standalone suite apps.

All data writes use an exclusive temporary file in the destination directory.
Publishing never overwrites an existing name. Copy does not modify source files.
Move removes a source only after verified, synced destination publication.
"""
from dataclasses import dataclass
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

CHUNK = 1024 * 1024
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
POLICIES = ("keep_all", "ask", "skip")
UNSUPPORTED_METADATA = frozenset((errno.ENOSYS, errno.EOPNOTSUPP, errno.ENOTSUP))
AT_FDCWD = -100
RENAME_NOREPLACE = 1
LIBC = ctypes.CDLL(None, use_errno=True)
RENAME = getattr(LIBC, "renameat2", None)
if RENAME:
    RENAME.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    RENAME.restype = ctypes.c_int


class Cancelled(Exception):
    pass


def identity(st):
    return st.st_dev, st.st_ino


def fingerprint(st):
    return (st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def mount_id(fd):
    for line in Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines():
        if line.startswith("mnt_id:"):
            return int(line.split()[1])
    raise RuntimeError("Mount identity unavailable.")


def readable(path):
    # Undecodable Linux filenames must never be passed straight to GTK.
    return os.fsencode(str(path)).decode("utf-8", errors="replace")


def validate_relative(parts):
    if not parts or any(p in ("", ".", "..") or "/" in p or "\0" in p for p in parts):
        raise ValueError("Invalid relative destination path.")
    return tuple(parts)


@dataclass(frozen=True)
class Item:
    source: Path
    parts: tuple
    expected: tuple
    size: int
    mode: int
    mtime_ns: int
    parent_identity: tuple


@dataclass
class Plan:
    files: list
    dirs: list
    source_dirs: set
    total: int
    excluded: list
    source_folders: list
    unmatched: int = 0


def build_plan(sources, destination, checkpoint=lambda:None, on_scan=lambda n,b:None, move=False, recursive=True, exclude_dir=lambda name:False, allow_parent_destination=False):
    if not sources:
        raise ValueError("Select at least one source file or folder.")
    dest=Path(destination).resolve(strict=True)
    if dest==Path("/") or not dest.is_dir():
        raise ValueError("Select a specific existing destination directory.")
    dest_ancestors={identity(p.stat()) for p in (dest,*dest.parents)}
    roots=[]
    seen=set()
    for raw in sources:
        path=Path(raw).absolute()
        st=path.lstat()
        if stat.S_ISLNK(st.st_mode):
            raise ValueError("Select the real source, not a symbolic link: "+readable(path))
        path=path.resolve(strict=True)
        if path==Path("/"):
            raise ValueError("Select specific files or folders, not the filesystem root.")
        if path in seen:
            continue
        seen.add(path)
        if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
            raise ValueError("Only regular files and directories are supported.")
        roots.append((path,st))
    selected_dirs=[p for p,st in roots if stat.S_ISDIR(st.st_mode)]
    roots=[(p,st) for p,st in roots if not any(other!=p and other in p.parents for other in selected_dirs)]
    for path,st in roots:
        if stat.S_ISDIR(st.st_mode):
            if identity(st) in dest_ancestors or (not allow_parent_destination and dest in path.parents):
                raise ValueError("Source and destination folder trees must not overlap.")
        elif move and any(identity(parent.stat())==identity(dest.stat()) for parent in path.parents):
            raise ValueError("Cannot move a selected file into its own destination tree.")
    plan=Plan([],[],set(),0,[],[])
    seen_dirs=set()
    for root,initial in roots:
        checkpoint()
        if stat.S_ISREG(initial.st_mode):
            if fingerprint(root.lstat())!=fingerprint(initial):
                raise ValueError("Source changed during scanning: "+readable(root))
            plan.files.append(Item(root,(root.name,),fingerprint(initial),initial.st_size,initial.st_mode,initial.st_mtime_ns,identity(root.parent.stat())))
            plan.total+=initial.st_size
            on_scan(len(plan.files),plan.total)
            continue
        rootfd=os.open(root,DIR_FLAGS)
        try:
            if identity(os.fstat(rootfd))!=identity(initial):
                raise ValueError("Source folder changed during scanning.")
            source_mount=mount_id(rootfd)
        finally:
            os.close(rootfd)
        pending=[(root,(root.name,),identity(initial))]
        while pending:
            checkpoint()
            path,parts,expected=pending.pop()
            fd=os.open(path,DIR_FLAGS)
            try:
                current=identity(os.fstat(fd))
                if current!=expected:
                    raise ValueError("Source directory changed: "+readable(path))
                if mount_id(fd)!=source_mount:
                    raise ValueError("Nested mount detected: "+readable(path))
                if current in dest_ancestors:
                    raise ValueError("Source aliases the destination or its ancestor.")
                if current in seen_dirs:
                    raise ValueError("Repeated or aliased source directory: "+readable(path))
                seen_dirs.add(current)
                plan.source_dirs.add(current)
                plan.dirs.append(validate_relative(parts))
                plan.source_folders.append((path,parts,current,identity(path.parent.stat()),source_mount))
                with os.scandir(fd) as entries:
                    for entry in entries:
                        checkpoint()
                        child=path/entry.name
                        rel=validate_relative((*parts,entry.name))
                        st=entry.stat(follow_symlinks=False)
                        if stat.S_ISDIR(st.st_mode):
                            if recursive and not exclude_dir(entry.name):
                                pending.append((child,rel,identity(st)))
                        elif stat.S_ISREG(st.st_mode):
                            plan.files.append(Item(child,rel,fingerprint(st),st.st_size,st.st_mode,st.st_mtime_ns,current))
                            plan.total+=st.st_size
                            on_scan(len(plan.files),plan.total)
                        else:
                            plan.excluded.append((str(child),"symbolic link or special file"))
            finally:
                os.close(fd)
    return plan


def present(fd,name):
    try:
        return os.stat(name,dir_fd=fd,follow_symlinks=False)
    except FileNotFoundError:
        return None


def numbered_name(name,index,limit=255):
    # Keep the extension, including common compound archive extensions.
    lower=name.lower()
    suffix=next((name[-len(s):] for s in (".tar.gz",".tar.bz2",".tar.xz",".tar.zst",".tar.lz4") if lower.endswith(s)),Path(name).suffix)
    stem=name[:-len(suffix)] if suffix else name
    tail=f" ({index})"+suffix
    if len(os.fsencode(tail))>=limit:
        tail=f" ({index})"
    while stem and len(os.fsencode(stem+tail))>limit:
        stem=stem[:-1]
    if not stem:
        stem="file"
    result=stem+tail
    if len(os.fsencode(result))>limit:
        raise ValueError("Destination filename length limit is too small.")
    return result


def next_name(fd,name,checkpoint=lambda:None):
    try:
        limit=os.fpathconf(fd,"PC_NAME_MAX")
        if limit<1: limit=255
    except (OSError,ValueError):
        limit=255
    for index in range(1,1000001):
        checkpoint()
        candidate=numbered_name(name,index,limit)
        if present(fd,candidate) is None:
            return candidate
    raise ValueError("Too many conflicts for "+readable(name))


def publish(fd,temp,name):
    """Atomic no-clobber rename, including filesystems without hardlinks."""
    if RENAME is not None:
        if RENAME(fd,os.fsencode(temp),fd,os.fsencode(name),RENAME_NOREPLACE)==0:
            return
        error=ctypes.get_errno()
        if error not in (errno.ENOSYS,errno.EINVAL,errno.EOPNOTSUPP,errno.ENOTSUP):
            raise OSError(error,os.strerror(error),name)
    # Safe fallback on filesystems that support hardlinks. Never use a
    # check-then-replace rename, even when no-clobber is unsupported.
    os.link(temp,name,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
    os.unlink(temp,dir_fd=fd)


class Destination:
    def __init__(self,path,forbidden):
        self.path=Path(path).resolve(strict=True)
        if self.path==Path("/"):
            raise ValueError("Destination cannot be the filesystem root.")
        self.fd=os.open(self.path,DIR_FLAGS)
        try:
            self.ident=identity(os.fstat(self.fd))
            self.mount=mount_id(self.fd)
            self.forbidden=forbidden
            if self.ident in forbidden:
                raise ValueError("Destination aliases a source folder.")
        except BaseException:
            os.close(self.fd)
            raise

    def check_root(self):
        current=os.open(self.path,DIR_FLAGS)
        try:
            if identity(os.fstat(current))!=self.ident or mount_id(current)!=self.mount:
                raise ValueError("Destination mount or directory changed.")
        finally:
            os.close(current)

    def directory(self,parts,sync=False):
        self.check_root()
        fd=os.dup(self.fd)
        try:
            for name in parts:
                validate_relative((name,))
                try:
                    os.mkdir(name,mode=0o755,dir_fd=fd)
                except FileExistsError:
                    pass
                child=os.open(name,DIR_FLAGS,dir_fd=fd)
                try:
                    if mount_id(child)!=self.mount or identity(os.fstat(child)) in self.forbidden:
                        raise ValueError("Destination path crosses a mount or aliases a source folder.")
                except BaseException:
                    os.close(child)
                    raise
                if sync:
                    try:
                        os.fsync(fd)
                    except BaseException:
                        os.close(child)
                        raise
                os.close(fd)
                fd=child
            return fd
        except BaseException:
            os.close(fd)
            raise

    def close(self):
        os.close(self.fd)


def digest_fd(fd,checkpoint,progress=lambda n:None):
    os.lseek(fd,0,os.SEEK_SET)
    digest=hashlib.sha256()
    while True:
        checkpoint()
        data=os.read(fd,CHUNK)
        if not data:
            break
        digest.update(data)
        progress(len(data))
    return digest.hexdigest()


def open_source(item):
    fd=os.open(item.source,FILE_FLAGS)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode) or fingerprint(os.fstat(fd))!=item.expected:
            raise ValueError("Source changed since scanning: "+readable(item.source))
        return fd
    except BaseException:
        os.close(fd)
        raise


def source_unchanged(item,fd):
    if fingerprint(os.fstat(fd))!=item.expected or fingerprint(item.source.lstat())!=item.expected:
        raise ValueError("Source changed during transfer: "+readable(item.source))


def remove_verified_source(item,sourcefd,dest,fd,name,published,checkpoint):
    """Only unlink the original regular file after rechecking both names.

    This is not a transaction spanning two filesystems; other programs must
    not change the selected files/directories while a move is in progress.
    """
    checkpoint()
    visible=dest.directory(item.parts[:-1])
    parent=None
    try:
        if identity(os.fstat(visible))!=identity(os.fstat(fd)):
            raise ValueError("Destination directory changed; source retained.")
        current=present(visible,name)
        if current is None or fingerprint(current)!=fingerprint(published):
            raise ValueError("Verified destination changed; source retained.")
        parent=os.open(item.source.parent,DIR_FLAGS)
        if identity(os.fstat(parent))!=item.parent_identity:
            raise ValueError("Source parent changed; source retained.")
        source_unchanged(item,sourcefd)
        current=present(parent,item.source.name)
        if current is None or fingerprint(current)!=item.expected:
            raise ValueError("Source changed; source retained.")
        # Do not pause between the final identity checks and unlink.
        os.unlink(item.source.name,dir_fd=parent)
    finally:
        if parent is not None:
            os.close(parent)
        os.close(visible)


def remove_empty_source_folder(path,expected,parent_expected,expected_mount):
    """Remove an original scanned directory only if still empty."""
    parent=os.open(path.parent,DIR_FLAGS)
    child=None
    try:
        if identity(os.fstat(parent))!=parent_expected:
            raise ValueError("Source directory parent changed.")
        current=present(parent,path.name)
        if current is None:
            return False
        if identity(current)!=expected or not stat.S_ISDIR(current.st_mode):
            raise ValueError("Source directory changed.")
        child=os.open(path.name,DIR_FLAGS,dir_fd=parent)
        if identity(os.fstat(child))!=expected or mount_id(child)!=expected_mount:
            raise ValueError("Source directory identity or mount changed.")
        # Never remove a mounted filesystem root.
        if mount_id(parent)!=expected_mount:
            return False
        try:
            os.rmdir(path.name,dir_fd=parent)
        except OSError as exc:
            if exc.errno in (errno.ENOTEMPTY,errno.EEXIST):
                return False
            raise
        return True
    finally:
        if child is not None:
            os.close(child)
        os.close(parent)


def identical(item,sourcefd,fd,name,existing,checkpoint):
    if not stat.S_ISREG(existing.st_mode) or existing.st_size!=item.size:
        return False
    other=os.open(name,FILE_FLAGS,dir_fd=fd)
    try:
        if fingerprint(os.fstat(other))!=fingerprint(existing):
            return False
        equal=digest_fd(sourcefd,checkpoint)==digest_fd(other,checkpoint)
        source_unchanged(item,sourcefd)
        now=present(fd,name)
        return equal and now is not None and fingerprint(now)==fingerprint(existing) and fingerprint(os.fstat(other))==fingerprint(existing)
    finally:
        os.close(other)


def log_path(sources,destination,kind="copy"):
    if kind not in ("copy","sort"):
        raise ValueError("Unknown transfer log kind.")
    base=Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state")
    trees=[Path(p).resolve() for p in (*sources,destination)]
    for directory in (base/"linux-workshop-toolkit"/"logs",Path("/var/tmp"),Path("/tmp")):
        directory=directory.resolve()
        if any(directory==p or p in directory.parents for p in trees):
            continue
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        fd,name=tempfile.mkstemp(prefix="lwt-super-"+kind+"-",suffix=".jsonl",dir=directory)
        os.close(fd)
        return Path(name)
    raise ValueError("No safe log location outside selected source and destination trees.")


class Transfer:
    """Threaded controller; snapshots and conflict answers are GUI-neutral."""
    def __init__(self,sources,destination,log,policy="keep_all",verify=True,skip_identical=False,move=False,planner=None,workers=1):
        if policy not in POLICIES:
            raise ValueError("Unknown conflict policy.")
        if type(workers) is not int or not 1<=workers<=32:
            raise ValueError("Worker count must be between 1 and 32.")
        self.requested_workers=workers
        # Interactive and duplicate-sensitive policies preserve sequential
        # ordering. Keep All uses atomic no-clobber publication with retries.
        self.workers=workers if policy=="keep_all" and not skip_identical else 1
        self.local=threading.local()
        self.log_lock=threading.Lock()
        self.failure=None
        self.sources=tuple(Path(p) for p in sources)
        self.destination=Path(destination)
        self.log=Path(log)
        self.policy=policy
        self.move=bool(move)
        self.planner=planner or build_plan
        self.verify=bool(verify) or self.move
        self.skip_identical=bool(skip_identical)
        self.cancel=threading.Event()
        self.finished=threading.Event()
        self.condition=threading.Condition()
        self.thread=None
        self.answer=None
        self.paused=False
        self.stats=dict(phase="Scanning",total=0,scanned=0,files=0,done=0,copied=0,
                        inflight=0,verified=0,verify_inflight=0,skipped=0,skipped_bytes=0,renamed=0,
                        errors=0,excluded=0,current="",conflict=None,reason=None,
                        workers=self.workers,active_workers=0,warnings=0,unmatched=0,metadata_warnings=0,unsupported_permissions=0,unsupported_timestamps=0,moved=0,moved_files=0,removed_dirs=0,retained_dirs=0)
        self.history=deque()
        self.started=0.
        self.last_snapshot=0.
        self.rate=0.
        self.eta=None

    def update(self,**values):
        with self.condition:
            for key in ("inflight","verify_inflight"):
                if key in values and hasattr(self.local,"progress"):
                    value=values.pop(key)
                    self.stats[key]+=value-self.local.progress[key]
                    self.local.progress[key]=value
            self.stats.update(values)

    def increment(self,**values):
        with self.condition:
            for key,value in values.items():
                self.stats[key]+=value
                if key in ("inflight","verify_inflight") and hasattr(self.local,"progress"):
                    self.local.progress[key]+=value

    def snapshot(self):
        with self.condition:
            result=dict(self.stats)
            result["paused"]=self.paused
            result["cancelled"]=self.cancel.is_set()
            elapsed=time.monotonic()-self.started if self.started else 0.
            result["elapsed"]=elapsed
            processed=result["copied"]+result["inflight"]+result["skipped_bytes"]
            result["processed"]=min(result["total"],processed)
            work=result["processed"]+(result["verified"]+result["verify_inflight"]+result["skipped_bytes"] if self.verify else 0)
            total_work=result["total"]*(2 if self.verify else 1)
            now=time.monotonic()
            # Sample wall-clock progress, including verification, so the ETA
            # includes real overhead rather than optimistic raw I/O speed.
            if not self.history or now-self.history[-1][0]>=.4:
                self.history.append((now,work,result["copied"]+result["inflight"]))
                while len(self.history)>2 and now-self.history[0][0]>12:
                    self.history.popleft()
            if len(self.history)>1:
                t0,p0,c0=self.history[0]
                t1,p1,c1=self.history[-1]
                span=t1-t0
                effective=max(0.,(p1-p0)/span) if span>=.5 else 0.
                self.rate=max(0.,(c1-c0)/span) if span>=.5 else 0.
                self.eta=(max(0,total_work-work)/effective if effective>0 else None)
            else:
                self.rate=0.
                self.eta=None
            if self.cancel.is_set() or self.paused or result["conflict"] or result["phase"] in ("Scanning","Cancelled","Incomplete","Completed","Completed with warnings"):
                result["rate"]=0.
                result["eta"]=None
            else:
                result["rate"]=self.rate
                result["eta"]=self.eta
            return result

    def checkpoint(self):
        with self.condition:
            while self.paused and not self.cancel.is_set():
                self.condition.wait(.25)
            if self.cancel.is_set():
                raise Cancelled()

    def request_cancel(self):
        self.cancel.set()
        with self.condition:
            self.paused=False
            self.condition.notify_all()

    def set_paused(self,value):
        with self.condition:
            self.paused=bool(value)
            self.history.clear()
            self.condition.notify_all()

    def choose(self,choice,apply=False):
        if choice not in ("keep_all","skip"):
            raise ValueError("Invalid conflict response.")
        with self.condition:
            if self.stats["conflict"] is not None and self.answer is None:
                self.answer=(choice,bool(apply))
                self.condition.notify_all()

    def ask(self,item,parts,existing,is_equal):
        with self.condition:
            self.answer=None
            self.stats["conflict"]=dict(source=readable(item.source),destination=readable(self.destination.joinpath(*parts)),
                                        incoming_size=item.size,existing_size=existing.st_size,
                                        incoming_mtime=item.mtime_ns,existing_mtime=existing.st_mtime_ns,
                                        existing_type="file" if stat.S_ISREG(existing.st_mode) else "non-file",
                                        identical=is_equal)
            try:
                while self.answer is None and not self.cancel.is_set():
                    self.condition.wait(.25)
                if self.cancel.is_set():
                    raise Cancelled()
                choice,apply=self.answer
                if apply:
                    self.policy=choice
                return choice
            finally:
                self.stats["conflict"]=None
                self.answer=None
                self.history.clear()

    def start(self):
        if self.thread is None:
            self.thread=threading.Thread(target=self.run,name="lwt-super-copy")
            self.thread.start()

    def record(self,handle,event,**fields):
        with self.log_lock:
            handle.write(json.dumps({"time":time.strftime("%Y-%m-%dT%H:%M:%S%z"),"event":event,**fields},
                                    ensure_ascii=True)+"\n")
            handle.flush()
            if event=="move_pending":
                os.fsync(handle.fileno())

    def copy_one(self,item,dest,handle):
        self.checkpoint()
        self.update(current=readable(item.source),phase="Copying",inflight=0,verify_inflight=0)
        fd=dest.directory(item.parts[:-1],sync=self.move)
        source=tempfd=None
        temp=None
        try:
            source=open_source(item)
            name=item.parts[-1]
            existing=present(fd,name)
            choice=self.policy
            equal=False
            if existing is not None:
                if self.skip_identical or choice=="ask":
                    self.update(phase="Checking duplicate")
                    equal=identical(item,source,fd,name,existing,self.checkpoint)
                    self.update(phase="Copying")
                if equal and self.skip_identical:
                    choice="skip"
                elif choice=="ask":
                    choice=self.ask(item,item.parts,existing,equal)
                if choice=="skip":
                    self.record(handle,"skipped",source=str(item.source),
                                destination=str(self.destination.joinpath(*item.parts)),
                                reason="identical" if equal else "conflict policy")
                    self.increment(skipped=1,skipped_bytes=item.size,done=1)
                    return
                name=next_name(fd,name,self.checkpoint)
            space=os.fstatvfs(fd)
            if space.f_bavail*space.f_frsize<item.size:
                raise OSError(errno.ENOSPC,"Insufficient destination free space.")
            candidate=".lwt-copy-"+secrets.token_hex(16)+".part"
            tempfd=os.open(candidate,os.O_RDWR|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
            temp=candidate
            temp_identity=identity(os.fstat(tempfd))
            digest=hashlib.sha256() if self.verify else None
            os.lseek(source,0,os.SEEK_SET)
            transferred=0
            while True:
                self.checkpoint()
                data=os.read(source,CHUNK)
                if not data:
                    break
                if transferred+len(data)>item.size:
                    raise ValueError("Source grew during transfer.")
                if digest:
                    digest.update(data)
                view=memoryview(data)
                while view:
                    count=os.write(tempfd,view)
                    if count<=0:
                        raise OSError("Destination write made no progress.")
                    view=view[count:]
                    transferred+=count
                    self.update(inflight=transferred)
            if transferred!=item.size:
                raise ValueError("Source size changed during transfer.")
            source_unchanged(item,source)
            # Preserve normal permissions and modification time without copying
            # setuid/setgid bits, ownership, ACLs or extended attributes.
            # Some FUSE/GVFS, SMB and other filesystems cannot apply Unix
            # mode bits or timestamps. Try each attribute independently:
            # a rejected chmod must not prevent an otherwise supported utime.
            for attribute,apply in (
                    ("permissions",lambda:os.fchmod(tempfd,stat.S_IMODE(item.mode)&0o777)),
                    ("modification time",lambda:os.utime(tempfd,ns=(item.mtime_ns,item.mtime_ns)))):
                try:
                    apply()
                except OSError as exc:
                    # Only an explicit unsupported-operation error permits
                    # metadata loss during Move. Actual I/O/permission errors
                    # still prevent source removal. Copy retains its prior
                    # best-effort metadata policy.
                    if self.move and exc.errno not in UNSUPPORTED_METADATA:
                        raise ValueError(f"Cannot preserve {attribute}; source retained: {exc}") from exc
                    counts={"warnings":1,"metadata_warnings":1}
                    unsupported=exc.errno in UNSUPPORTED_METADATA
                    if unsupported:
                        counts["unsupported_permissions" if attribute=="permissions" else "unsupported_timestamps"]=1
                    self.increment(**counts)
                    self.record(handle,"metadata_warning",source=str(item.source),unsupported=unsupported,errno=exc.errno,
                                attribute=attribute,reason=str(exc),
                                destination=str(self.destination.joinpath(*item.parts[:-1],name)))
            os.fsync(tempfd)
            verified=False
            if digest:
                self.update(phase="Verifying destination")
                check=digest_fd(tempfd,self.checkpoint,lambda n:self.increment(verify_inflight=n))
                if check!=digest.hexdigest() or os.fstat(tempfd).st_size!=item.size:
                    raise ValueError("Destination SHA-256 verification failed.")
                verified=True
            source_unchanged(item,source)
            self.checkpoint()
            # Reopen the visible directory and confirm it still identifies
            # the descriptor receiving this transfer.
            visible=dest.directory(item.parts[:-1])
            try:
                if identity(os.fstat(visible))!=identity(os.fstat(fd)):
                    raise ValueError("Destination directory changed.")
            finally:
                os.close(visible)
            current=present(fd,temp)
            if current is None or identity(current)!=temp_identity:
                raise ValueError("Temporary destination file changed.")
            while True:
                try:
                    publish(fd,temp,name)
                    break
                except FileExistsError:
                    if choice!="keep_all":
                        raise ValueError("A new conflict appeared during copying; no file was overwritten.")
                    name=next_name(fd,item.parts[-1],self.checkpoint)
            temp=None
            published=present(fd,name)
            if published is None or identity(published)!=temp_identity:
                raise ValueError("Published destination identity changed.")
            sync_error=None
            try:
                os.fsync(fd)
            except OSError as exc:
                sync_error=exc
                self.increment(warnings=1)
                self.record(handle,"directory_sync_warning",reason=str(exc))
            with self.condition:
                self.stats["copied"]+=item.size
                self.stats["verified"]+=item.size if verified else 0
                self.stats["done"]+=1
                self.stats["renamed"]+=int(name!=item.parts[-1])
                self.update(inflight=0,verify_inflight=0)
            self.record(handle,"copied",source=str(item.source),
                        destination=str(self.destination.joinpath(*item.parts[:-1],name)),
                        bytes=item.size,sha256=digest.hexdigest() if digest else None,
                        verified=verified,renamed=name!=item.parts[-1])
            if self.move:
                if not verified or sync_error is not None:
                    raise ValueError("Destination could not be verified and synced; original retained.")
                self.update(phase="Removing verified original")
                # Preserve a durable record before changing the source. If
                # logging fails, the source remains and the job stops.
                self.record(handle,"move_pending",source=str(item.source),
                            destination=str(self.destination.joinpath(*item.parts[:-1],name)),
                            sha256=digest.hexdigest())
                remove_verified_source(item,source,dest,fd,name,published,self.checkpoint)
                self.increment(moved=item.size,moved_files=1)
                self.record(handle,"moved",source=str(item.source),
                            destination=str(self.destination.joinpath(*item.parts[:-1],name)),
                            bytes=item.size,sha256=digest.hexdigest())
        finally:
            if tempfd is not None:
                os.close(tempfd)
            if temp is not None:
                try:
                    current=present(fd,temp)
                    if current is not None and identity(current)==temp_identity:
                        os.unlink(temp,dir_fd=fd)
                except (OSError,UnboundLocalError) as exc:
                    self.increment(warnings=1)
                    self.record(handle,"cleanup_warning",file=temp,reason=str(exc))
            if source is not None:
                os.close(source)
            os.close(fd)
            self.update(inflight=0,verify_inflight=0)

    def process_item(self,item,dest,handle):
        self.local.progress={"inflight":0,"verify_inflight":0}
        self.increment(active_workers=1)
        try:
            self.copy_one(item,dest,handle)
        except Cancelled:
            raise
        except Exception as exc:
            with self.condition:
                if self.failure is None:
                    self.failure=(exc,str(item.source))
                self.request_cancel()
            raise
        finally:
            self.update(inflight=0,verify_inflight=0)
            self.increment(active_workers=-1)
            del self.local.progress

    def process_files(self,files,dest,handle):
        if self.workers==1:
            for item in files:
                self.checkpoint()
                self.process_item(item,dest,handle)
            return
        iterator=iter(files)
        with ThreadPoolExecutor(max_workers=self.workers,thread_name_prefix="lwt-transfer") as pool:
            pending=set()
            try:
                def fill():
                    while len(pending)<self.workers:
                        self.checkpoint()
                        item=next(iterator,None)
                        if item is None:
                            break
                        pending.add(pool.submit(self.process_item,item,dest,handle))
                fill()
                while pending:
                    done,pending=wait(pending,return_when=FIRST_COMPLETED)
                    for future in done:
                        future.result()
                    fill()
            except BaseException:
                self.request_cancel()
                for future in pending:
                    future.cancel()
                raise

    def run(self):
        self.started=time.monotonic()
        dest=None
        try:
            with self.log.open("a",encoding="utf-8") as handle:
                self.record(handle,"started",sources=[str(p) for p in self.sources],
                            destination=str(self.destination),policy=self.policy,verify=self.verify,
                            skip_identical=self.skip_identical,move=self.move,workers=self.workers,requested_workers=self.requested_workers)
                try:
                    dest=Destination(self.destination,set())
                    plan=self.planner(self.sources,self.destination,self.checkpoint,
                                    lambda n,b:self.update(scanned=n,total=b),move=self.move)
                    self.update(total=plan.total,files=len(plan.files),excluded=len(plan.excluded),unmatched=plan.unmatched,phase="Preparing folders")
                    for path,reason in plan.excluded:
                        self.record(handle,"excluded",source=path,reason=reason)
                    if plan.unmatched:
                        self.record(handle,"unmatched_retained",files=plan.unmatched)
                    dest.check_root()
                    dest.forbidden=plan.source_dirs
                    if dest.ident in dest.forbidden:
                        raise ValueError("Destination aliases a source folder.")
                    for parts in plan.dirs:
                        self.checkpoint()
                        fd=dest.directory(parts,sync=self.move)
                        try:
                            if self.move:
                                os.fsync(fd)
                        finally:
                            os.close(fd)
                    self.process_files(plan.files,dest,handle)
                    if self.move:
                        self.update(phase="Cleaning empty source folders")
                        # A cancelled or failed move leaves the directory
                        # tree alone. Skipped and excluded files keep their
                        # original folders. Only scanned empty directories
                        # can be removed, deepest first.
                        for path,parts,expected,parent_expected,expected_mount in reversed(plan.source_folders):
                            self.checkpoint()
                            try:
                                # Reconfirm the destination folder exists and is synced
                                # before removing even an empty source folder.
                                output=dest.directory(parts,sync=True)
                                try:
                                    os.fsync(output)
                                finally:
                                    os.close(output)
                                if remove_empty_source_folder(path,expected,parent_expected,expected_mount):
                                    self.increment(removed_dirs=1)
                                    self.record(handle,"removed_empty_folder",source=str(path))
                                else:
                                    self.increment(retained_dirs=1)
                                    self.record(handle,"source_folder_retained",source=str(path),reason="not empty or mount root")
                            except (OSError,ValueError) as exc:
                                self.increment(warnings=1,retained_dirs=1)
                                self.record(handle,"source_folder_retained",source=str(path),reason=str(exc))
                    self.update(phase="Completed" if not plan.excluded and not self.stats["warnings"]
                                and not (self.move and (self.stats["skipped"] or self.stats["retained_dirs"]))
                                else "Completed with warnings")
                except Exception as exc:
                    if isinstance(exc,Cancelled) and self.failure is None:
                        self.update(phase="Cancelled",reason="Cancelled; completed destination files retained. Unmoved originals remain.")
                    else:
                        error,source=self.failure or (exc,self.stats["current"])
                        self.increment(errors=1)
                        self.update(phase="Incomplete",reason=str(error))
                        self.record(handle,"error",reason=str(error),source=source)
                finally:
                    if dest is not None:
                        dest.close()
                    result=self.snapshot()
                    self.record(handle,"finished",**result)
        except (OSError,ValueError,RuntimeError) as exc:
            self.update(phase="Incomplete",reason=str(exc))
            self.increment(errors=1)
        finally:
            self.finished.set()
