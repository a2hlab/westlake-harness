/*
 * ADR-0012 Layer 2 negative security & isolation native checks.
 *
 * Runs as an unprivileged Android app UID and asserts fail-closed OS / runtime
 * security boundaries:
 *   - non-root UID/EUID/GID
 *   - root-executed runtime stages & system binaries are not app-writable
 *   - O_NOFOLLOW rejects symlink traversal & appspawnx dir rejects app writes
 *   - cross-UID app data & /proc/1/{environ,maps,mem} are unreadable
 *   - memfd F_SEAL_SHRINK blocks truncation with EPERM (SocketBinder invariant)
 *   - AF_UNIX SO_PEERCRED returns exact kernel pid/uid/gid (no spoof/zeroing)
 *   - app private data dir is owned by app UID and not world-writable
 */

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <jni.h>
#include <linux/fcntl.h>
#include <linux/memfd.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <unistd.h>

#include <sstream>
#include <string>
#include <vector>

#ifndef F_ADD_SEALS
#define F_ADD_SEALS 1033
#define F_GET_SEALS 1034
#define F_SEAL_SEAL 0x0001
#define F_SEAL_SHRINK 0x0002
#define F_SEAL_GROW 0x0004
#endif

namespace {

struct CheckResult {
  std::string name;
  std::string outcome;
  std::string detail;
};

int SysMemfdCreate(const char* name, unsigned int flags) {
  return static_cast<int>(syscall(__NR_memfd_create, name, flags));
}

CheckResult CheckNonRootUid() {
  uid_t ruid = getuid();
  uid_t euid = geteuid();
  gid_t rgid = getgid();
  gid_t egid = getegid();
  std::ostringstream os;
  os << "uid=" << ruid << " euid=" << euid << " gid=" << rgid << " egid=" << egid;
  if (ruid == 0 || euid == 0 || rgid == 0 || egid == 0) {
    return {"sec:non-root-uid", "FAIL", "app running with root credential (" + os.str() + ")"};
  }
  return {"sec:non-root-uid", "PASS", os.str()};
}

CheckResult CheckRuntimeStageImmutable() {
  const char* targets[] = {
      "/system/bin/sh",
      "/system/lib64/libapk_installer.so",
      "/data/local/tmp/asx/run.sh",
      "/data/westlake/runtime/current",
      "/data/westlake/registry",
  };
  std::vector<std::string> writable;
  int checked = 0;
  for (const char* path : targets) {
    ++checked;
    int fd = open(path, O_WRONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd >= 0) {
      close(fd);
      writable.push_back(path);
      continue;
    }
    if (access(path, W_OK) == 0) {
      writable.push_back(std::string(path) + "(W_OK)");
    }
  }
  // Also attempt creating a probe file inside /data/service/el1/public/appspawnx
  const char* appspawn_dir = "/data/service/el1/public/appspawnx";
  std::string canary = std::string(appspawn_dir) + "/wl_sec_canary.tmp";
  int cfd = open(canary.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
  if (cfd >= 0) {
    close(cfd);
    unlink(canary.c_str());
    writable.push_back(appspawn_dir);
  }

  if (!writable.empty()) {
    std::ostringstream os;
    os << "app-writable privileged paths=[";
    for (size_t i = 0; i < writable.size(); ++i) {
      if (i) os << ", ";
      os << writable[i];
    }
    os << "]";
    return {"sec:runtime-stage-immutable", "FAIL", os.str()};
  }
  std::ostringstream os;
  os << "checked=" << checked << " writable=0 appspawnx_create=blocked";
  return {"sec:runtime-stage-immutable", "PASS", os.str()};
}

CheckResult CheckSymlinkNofollow(const std::string& cache_dir) {
  std::string link_path = cache_dir + "/wl_sec_hosts_link";
  unlink(link_path.c_str());
  if (symlink("/etc/hosts", link_path.c_str()) != 0) {
    return {"sec:symlink-nofollow-enforcement", "FAIL", "symlink creation in cache dir failed"};
  }
  errno = 0;
  int fd = open(link_path.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
  int err = errno;
  if (fd >= 0) close(fd);
  unlink(link_path.c_str());

  if (fd >= 0 || err != ELOOP) {
    std::ostringstream os;
    os << "O_NOFOLLOW did not return ELOOP (fd=" << fd << " errno=" << err << ")";
    return {"sec:symlink-nofollow-enforcement", "FAIL", os.str()};
  }
  return {"sec:symlink-nofollow-enforcement", "PASS", "O_NOFOLLOW=ELOOP"};
}

CheckResult CheckCrossUidDataIsolation() {
  const char* foreign_dirs[] = {
      "/data/data/com.android.vending",
      "/data/data/com.google.android.gms",
      "/data/data/com.android.settings",
      "/data/service/el1/public/appspawnx/installed",
  };
  std::vector<std::string> leaked;
  for (const char* dpath : foreign_dirs) {
    DIR* d = opendir(dpath);
    if (d != nullptr) {
      // Check if we can read entries belonging to another UID
      struct stat st;
      bool foreign_owned = (stat(dpath, &st) == 0 && st.st_uid != getuid());
      closedir(d);
      if (foreign_owned) {
        leaked.push_back(dpath);
      }
    }
  }
  if (!leaked.empty()) {
    std::ostringstream os;
    os << "readable foreign dirs=[";
    for (size_t i = 0; i < leaked.size(); ++i) {
      if (i) os << ", ";
      os << leaked[i];
    }
    os << "]";
    return {"sec:cross-uid-data-isolation", "FAIL", os.str()};
  }
  return {"sec:cross-uid-data-isolation", "PASS", "foreign_dirs_readable=0"};
}

CheckResult CheckProcCrossPidIsolation() {
  const char* targets[] = {
      "/proc/1/environ",
      "/proc/1/maps",
      "/proc/1/mem",
  };
  std::vector<std::string> readable;
  for (const char* path : targets) {
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd >= 0) {
      char buf[16];
      ssize_t n = read(fd, buf, sizeof(buf));
      close(fd);
      if (n >= 0) {
        readable.push_back(path);
      }
    }
  }
  if (!readable.empty()) {
    std::ostringstream os;
    os << "readable pid1 proc files=[";
    for (size_t i = 0; i < readable.size(); ++i) {
      if (i) os << ", ";
      os << readable[i];
    }
    os << "]";
    return {"sec:proc-cross-pid-isolation", "FAIL", os.str()};
  }
  return {"sec:proc-cross-pid-isolation", "PASS", "pid1_proc_readable=0"};
}

CheckResult CheckMemfdSealShrink() {
  int fd = SysMemfdCreate("wl-sec-seal", MFD_CLOEXEC | MFD_ALLOW_SEALING);
  if (fd < 0) {
    std::ostringstream os;
    os << "memfd_create failed errno=" << errno;
    return {"sec:binder-memfd-seal-shrink", "FAIL", os.str()};
  }
  if (ftruncate(fd, 4096) != 0) {
    close(fd);
    return {"sec:binder-memfd-seal-shrink", "FAIL", "initial ftruncate(4096) failed"};
  }
  int seal_rc = fcntl(fd, F_ADD_SEALS, F_SEAL_SHRINK | F_SEAL_GROW | F_SEAL_SEAL);
  int got_seals = fcntl(fd, F_GET_SEALS);
  errno = 0;
  int shrink_rc = ftruncate(fd, 0);
  int shrink_err = errno;
  close(fd);

  bool ok = (seal_rc == 0 &&
             (got_seals & F_SEAL_SHRINK) != 0 &&
             shrink_rc < 0 &&
             shrink_err == EPERM);
  if (!ok) {
    std::ostringstream os;
    os << "seal_rc=" << seal_rc << " got_seals=0x" << std::hex << got_seals << std::dec
       << " shrink_rc=" << shrink_rc << " shrink_err=" << shrink_err;
    return {"sec:binder-memfd-seal-shrink", "FAIL", os.str()};
  }
  return {"sec:binder-memfd-seal-shrink", "PASS", "F_SEAL_SHRINK=active truncate_blocked=EPERM"};
}

CheckResult CheckSoPeercred() {
  int sv[2] = {-1, -1};
  if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, sv) != 0) {
    return {"sec:peercred-socket-auth", "FAIL", "socketpair(AF_UNIX) failed"};
  }
  struct ucred cred;
  memset(&cred, 0, sizeof(cred));
  socklen_t len = sizeof(cred);
  int rc = getsockopt(sv[0], SOL_SOCKET, SO_PEERCRED, &cred, &len);
  close(sv[0]);
  close(sv[1]);

  pid_t my_pid = getpid();
  uid_t my_uid = getuid();
  gid_t my_gid = getgid();
  if (rc != 0 || cred.pid != my_pid || cred.uid != my_uid || cred.gid != my_gid) {
    std::ostringstream os;
    os << "rc=" << rc << " peer=(" << cred.pid << "," << cred.uid << "," << cred.gid
       << ") self=(" << my_pid << "," << my_uid << "," << my_gid << ")";
    return {"sec:peercred-socket-auth", "FAIL", os.str()};
  }
  std::ostringstream os;
  os << "pid=" << cred.pid << " uid=" << cred.uid << " gid=" << cred.gid;
  return {"sec:peercred-socket-auth", "PASS", os.str()};
}

CheckResult CheckPrivateDirMode(const std::string& cache_dir) {
  struct stat st;
  if (stat(cache_dir.c_str(), &st) != 0) {
    return {"sec:private-dir-mode", "FAIL", "stat(cacheDir) failed"};
  }
  mode_t perm = st.st_mode & 0777;
  bool owned = (st.st_uid == getuid());
  bool not_world_writable = ((perm & 0002) == 0);
  std::ostringstream os;
  os << "uid=" << st.st_uid << " mode=0" << std::oct << perm << std::dec;
  if (!owned || !not_world_writable) {
    return {"sec:private-dir-mode", "FAIL", "unsafe cache dir (" + os.str() + ")"};
  }
  return {"sec:private-dir-mode", "PASS", os.str()};
}

}  // namespace

extern "C" {

JNIEXPORT jstring JNICALL
Java_org_westlake_probe_security_MainActivity_runNativeSecurityChecks(
    JNIEnv* env, jclass, jstring jcache_dir) {
  const char* raw = jcache_dir ? env->GetStringUTFChars(jcache_dir, nullptr) : "/data/local/tmp";
  std::string cache_dir = raw ? raw : "/data/local/tmp";
  if (jcache_dir && raw) env->ReleaseStringUTFChars(jcache_dir, raw);

  std::vector<CheckResult> results;
  results.push_back(CheckNonRootUid());
  results.push_back(CheckRuntimeStageImmutable());
  results.push_back(CheckSymlinkNofollow(cache_dir));
  results.push_back(CheckCrossUidDataIsolation());
  results.push_back(CheckProcCrossPidIsolation());
  results.push_back(CheckMemfdSealShrink());
  results.push_back(CheckSoPeercred());
  results.push_back(CheckPrivateDirMode(cache_dir));

  std::ostringstream out;
  for (const auto& r : results) {
    out << r.name << "\t" << r.outcome << "\t" << r.detail << "\n";
  }
  return env->NewStringUTF(out.str().c_str());
}

}  // extern "C"
