/*
 * Layer 2 Bionic/NDK ABI & POSIX conformance probe (ADR-0010 L2.2 + ADR-0011).
 *
 * Exercises both:
 *   1. Built-in Bionic/NDK/JNI ABI contracts targeting dual-domain musl/Bionic
 *      regressions (errno, struct addrinfo, stdio/__sF, pthread/TLS/CLOCK_MONOTONIC,
 *      sysconf/_SC_*, stat/dirent/O_NOFOLLOW, sigaction/sigset_t, fortify/libm,
 *      dlopen/dladdr, epoll/eventfd/pipe2, and synchronized native JNI locking).
 *   2. Curated unmodified upstream AOSP bionic-unit-tests (when compiled with
 *      BIONIC_TESTS_DIR pointing at bionic-android15/tests), filtered via
 *      probes/bionic-conformance/exclusions.json.
 */

#include <android/api-level.h>
#include <arpa/inet.h>
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <jni.h>
#include <math.h>
#include <netdb.h>
#include <netinet/in.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/eventfd.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

#include <atomic>
#include <sstream>
#include <string>
#include <type_traits>
#include <vector>

#include <gtest/gtest.h>

namespace {

struct ContractLine {
  std::string name;
  std::string outcome;  // PASS, ABSENT, FAIL
  std::string detail;
};

static int g_sync_native_counter = 0;

// ---- 1. Thread-local errno & strerror_r ------------------------------------

struct ErrnoArg {
  int expected;
  bool ok;
};

void* ErrnoWorker(void* raw) {
  auto* arg = static_cast<ErrnoArg*>(raw);
  arg->ok = true;
  for (int i = 0; i < 4000; ++i) {
    errno = arg->expected;
    if ((i & 31) == 0) sched_yield();
    if (errno != arg->expected) {
      arg->ok = false;
      return nullptr;
    }
  }
  return nullptr;
}

static std::string CallStrerrorR(int err) {
  char buf[128] = {0};
  auto eval = [&](auto res) -> std::string {
    if constexpr (std::is_pointer_v<decltype(res)>) {
      return res ? std::string(res) : std::string();
    } else {
      return res == 0 ? std::string(buf) : std::string();
    }
  };
  return eval(strerror_r(err, buf, sizeof(buf)));
}

ContractLine CheckErrnoAndStrerror() {
  const int codes[8] = {ENOENT, EAGAIN, EINVAL, EACCES, EPIPE, ERANGE, EBADF, ENOMEM};
  pthread_t tids[8];
  ErrnoArg args[8];
  for (int i = 0; i < 8; ++i) {
    args[i] = {codes[i], false};
    if (pthread_create(&tids[i], nullptr, ErrnoWorker, &args[i]) != 0) {
      return {"bionic:errno-and-strerror", "FAIL", "pthread_create failed"};
    }
  }
  int bad = 0;
  for (int i = 0; i < 8; ++i) {
    pthread_join(tids[i], nullptr);
    if (!args[i].ok) ++bad;
  }
  std::string msg = CallStrerrorR(ENOENT);
  if (bad != 0) {
    return {"bionic:errno-and-strerror", "FAIL", "cross-thread errno clobbered"};
  }
  if (msg.empty()) {
    return {"bionic:errno-and-strerror", "FAIL", "strerror_r(ENOENT) empty"};
  }
  std::ostringstream os;
  os << "threads=8 bad=0 enoent=\"" << msg << "\"";
  return {"bionic:errno-and-strerror", "PASS", os.str()};
}

// ---- 2. struct addrinfo layout & getaddrinfo / inet_pton -------------------

ContractLine CheckAddrinfoAndNetdb() {
  struct addrinfo hints;
  memset(&hints, 0, sizeof(hints));
  hints.ai_family = AF_INET;
  hints.ai_socktype = SOCK_STREAM;
  hints.ai_flags = AI_NUMERICHOST;

  struct addrinfo* res = nullptr;
  int rc = getaddrinfo("127.0.0.1", "443", &hints, &res);
  if (rc != 0 || !res) {
    std::ostringstream os;
    os << "getaddrinfo(127.0.0.1:443) rc=" << rc;
    return {"bionic:addrinfo-and-netdb", "FAIL", os.str()};
  }
  bool ok = (res->ai_family == AF_INET &&
             res->ai_addr != nullptr &&
             res->ai_addrlen >= sizeof(struct sockaddr_in));
  char ip[INET_ADDRSTRLEN] = {0};
  uint16_t port = 0;
  if (ok) {
    auto* sin = reinterpret_cast<struct sockaddr_in*>(res->ai_addr);
    port = ntohs(sin->sin_port);
    inet_ntop(AF_INET, &sin->sin_addr, ip, sizeof(ip));
    ok = (port == 443 && strcmp(ip, "127.0.0.1") == 0);
  }
  freeaddrinfo(res);

  struct in6_addr v6;
  char ip6[INET6_ADDRSTRLEN] = {0};
  int p6 = inet_pton(AF_INET6, "::1", &v6);
  const char* n6 = inet_ntop(AF_INET6, &v6, ip6, sizeof(ip6));
  if (!ok || p6 != 1 || !n6 || strcmp(ip6, "::1") != 0) {
    std::ostringstream os;
    os << "layout/netdb mismatch ip=" << ip << " port=" << port << " v6=" << ip6;
    return {"bionic:addrinfo-and-netdb", "FAIL", os.str()};
  }
  std::ostringstream os;
  os << "sizeof=" << sizeof(struct addrinfo)
     << " off_addr=" << offsetof(struct addrinfo, ai_addr)
     << " off_canon=" << offsetof(struct addrinfo, ai_canonname)
     << " v4=" << ip << ":" << port << " v6=" << ip6;
  return {"bionic:addrinfo-and-netdb", "PASS", os.str()};
}

// ---- 3. stdio / __sF / fmemopen / open_memstream ---------------------------

ContractLine CheckStdioAndSF() {
  if (!stdin || !stdout || !stderr) {
    return {"bionic:stdio-and-sF", "FAIL", "null standard FILE*"};
  }
  void* sf = dlsym(RTLD_DEFAULT, "__sF");
  char small[8] = {0};
  int need = snprintf(small, sizeof(small), "westlake-%d", 12345);
  if (need != 14 || strcmp(small, "westlak") != 0) {
    return {"bionic:stdio-and-sF", "FAIL", "snprintf truncation mismatch"};
  }

  const char* src = "line1\nline2\n";
  FILE* mf = fmemopen(const_cast<char*>(src), strlen(src), "r");
  if (!mf) {
    return {"bionic:stdio-and-sF", "FAIL", "fmemopen returned NULL"};
  }
  char* line = nullptr;
  size_t cap = 0;
  ssize_t n1 = getline(&line, &cap, mf);
  bool l1_ok = (n1 == 6 && line && strcmp(line, "line1\n") == 0);
  ssize_t n2 = getline(&line, &cap, mf);
  bool l2_ok = (n2 == 6 && line && strcmp(line, "line2\n") == 0);
  free(line);
  fclose(mf);

  char* membuf = nullptr;
  size_t memsz = 0;
  FILE* ms = open_memstream(&membuf, &memsz);
  if (!ms) {
    return {"bionic:stdio-and-sF", "FAIL", "open_memstream returned NULL"};
  }
  fprintf(ms, "ok:%d", 42);
  fclose(ms);
  bool ms_ok = (membuf && memsz == 5 && strcmp(membuf, "ok:42") == 0);
  free(membuf);

  if (!l1_ok || !l2_ok || !ms_ok) {
    return {"bionic:stdio-and-sF", "FAIL", "fmemopen/open_memstream round-trip mismatch"};
  }
  std::ostringstream os;
  os << "sF=" << (sf ? "present" : "absent") << " snprintf=OK fmemopen=OK memstream=OK";
  return {"bionic:stdio-and-sF", "PASS", os.str()};
}

// ---- 4. pthread key destructors, thread_local TLS, CLOCK_MONOTONIC cond ----

static pthread_key_t g_tls_key;
static std::atomic<int> g_tls_dtors{0};
static thread_local int g_cpp_tls = 0;

void TlsDtor(void* p) {
  if (p) {
    g_tls_dtors.fetch_add(1, std::memory_order_relaxed);
    free(p);
  }
}

struct TlsWorkerArg {
  int id;
  bool ok;
};

void* TlsWorker(void* raw) {
  auto* arg = static_cast<TlsWorkerArg*>(raw);
  g_cpp_tls = 1000 + arg->id;
  int* heap = static_cast<int*>(malloc(sizeof(int)));
  *heap = arg->id;
  pthread_setspecific(g_tls_key, heap);
  sched_yield();
  int* got = static_cast<int*>(pthread_getspecific(g_tls_key));
  arg->ok = (got && *got == arg->id && g_cpp_tls == 1000 + arg->id);
  return nullptr;
}

ContractLine CheckPthreadTlsAndSync() {
  g_tls_dtors.store(0);
  if (pthread_key_create(&g_tls_key, TlsDtor) != 0) {
    return {"bionic:pthread-tls-and-sync", "FAIL", "pthread_key_create failed"};
  }
  pthread_t tids[8];
  TlsWorkerArg args[8];
  for (int i = 0; i < 8; ++i) {
    args[i] = {i + 1, false};
    if (pthread_create(&tids[i], nullptr, TlsWorker, &args[i]) != 0) {
      pthread_key_delete(g_tls_key);
      return {"bionic:pthread-tls-and-sync", "FAIL", "pthread_create failed"};
    }
  }
  int bad = 0;
  for (int i = 0; i < 8; ++i) {
    pthread_join(tids[i], nullptr);
    if (!args[i].ok) ++bad;
  }
  pthread_key_delete(g_tls_key);

  // Recursive mutex
  pthread_mutexattr_t mattr;
  pthread_mutexattr_init(&mattr);
  pthread_mutexattr_settype(&mattr, PTHREAD_MUTEX_RECURSIVE);
  pthread_mutex_t mtx;
  pthread_mutex_init(&mtx, &mattr);
  int m1 = pthread_mutex_lock(&mtx);
  int m2 = pthread_mutex_lock(&mtx);
  pthread_mutex_unlock(&mtx);
  pthread_mutex_unlock(&mtx);
  pthread_mutex_destroy(&mtx);
  pthread_mutexattr_destroy(&mattr);

  // CLOCK_MONOTONIC cond timedwait
  pthread_condattr_t cattr;
  pthread_condattr_init(&cattr);
  int setclk = pthread_condattr_setclock(&cattr, CLOCK_MONOTONIC);
  pthread_cond_t cond;
  pthread_cond_init(&cond, &cattr);
  pthread_mutex_t cmtx = PTHREAD_MUTEX_INITIALIZER;
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  ts.tv_nsec += 15 * 1000 * 1000;
  if (ts.tv_nsec >= 1000000000L) {
    ts.tv_sec += 1;
    ts.tv_nsec -= 1000000000L;
  }
  pthread_mutex_lock(&cmtx);
  int tw = pthread_cond_timedwait(&cond, &cmtx, &ts);
  pthread_mutex_unlock(&cmtx);
  pthread_cond_destroy(&cond);
  pthread_condattr_destroy(&cattr);
  pthread_mutex_destroy(&cmtx);

  int dtors = g_tls_dtors.load();
  if (bad != 0 || dtors != 8 || m1 != 0 || m2 != 0 || setclk != 0 || tw != ETIMEDOUT) {
    std::ostringstream os;
    os << "bad=" << bad << " dtors=" << dtors << " rmtx=" << m1 << "/" << m2
       << " setclk=" << setclk << " timedwait=" << tw;
    return {"bionic:pthread-tls-and-sync", "FAIL", os.str()};
  }
  return {"bionic:pthread-tls-and-sync", "PASS",
          "threads=8 dtors=8 recursive=OK cond_monotonic=ETIMEDOUT"};
}

// ---- 5. sysconf(_SC_*) & limits parity -------------------------------------

ContractLine CheckSysconfAndLimits() {
  long pg = sysconf(_SC_PAGESIZE);
  int gp = getpagesize();
  long cpus = sysconf(_SC_NPROCESSORS_ONLN);
  long tck = sysconf(_SC_CLK_TCK);
  long open_max = sysconf(_SC_OPEN_MAX);
  bool pg_ok = (pg >= 4096 && pg <= 65536 && (pg & (pg - 1)) == 0 && pg == gp);
  if (!pg_ok || cpus < 1 || tck <= 0 || open_max < 64) {
    std::ostringstream os;
    os << "pg=" << pg << "/" << gp << " cpus=" << cpus
       << " tck=" << tck << " open_max=" << open_max;
    return {"bionic:sysconf-and-limits", "FAIL", os.str()};
  }
  std::ostringstream os;
  os << "pagesize=" << pg << " cpus=" << cpus << " clk_tck=" << tck << " open_max=" << open_max;
  return {"bionic:sysconf-and-limits", "PASS", os.str()};
}

// ---- 6. stat / lstat / openat(O_NOFOLLOW) / dirent -------------------------

ContractLine CheckStatAndDirent(const std::string& cache_dir) {
  std::string base = cache_dir + "/wl_bionic_probe_dir";
  mkdir(base.c_str(), 0700);
  std::string fpath = base + "/payload.txt";
  std::string lpath = base + "/payload.lnk";
  unlink(fpath.c_str());
  unlink(lpath.c_str());

  const char* data = "westlake-bionic-stat-dirent-37bytes!\n";
  int fd = open(fpath.c_str(), O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
  if (fd < 0) {
    return {"bionic:stat-and-dirent-layout", "FAIL", "open create failed"};
  }
  ssize_t wr = write(fd, data, strlen(data));
  struct stat fst;
  int fr = fstat(fd, &fst);
  close(fd);

  int sr = symlink("payload.txt", lpath.c_str());
  struct stat st;
  struct stat lst;
  int strc = stat(fpath.c_str(), &st);
  int lstrc = lstat(lpath.c_str(), &lst);

  int dfd = open(base.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
  errno = 0;
  int nofollow_fd = (dfd >= 0) ? openat(dfd, "payload.lnk", O_RDONLY | O_NOFOLLOW) : -1;
  int nofollow_err = errno;
  if (nofollow_fd >= 0) close(nofollow_fd);
  if (dfd >= 0) close(dfd);

  bool saw_file = false;
  bool saw_link = false;
  DIR* d = opendir(base.c_str());
  if (d) {
    while (struct dirent* ent = readdir(d)) {
      if (strcmp(ent->d_name, "payload.txt") == 0) saw_file = true;
      if (strcmp(ent->d_name, "payload.lnk") == 0) saw_link = true;
    }
    closedir(d);
  }
  unlink(lpath.c_str());
  unlink(fpath.c_str());
  rmdir(base.c_str());

  bool ok = (wr == static_cast<ssize_t>(strlen(data)) &&
             fr == 0 && strc == 0 && lstrc == 0 && sr == 0 &&
             S_ISREG(st.st_mode) && S_ISLNK(lst.st_mode) &&
             st.st_size == static_cast<off_t>(strlen(data)) &&
             fst.st_ino == st.st_ino &&
             nofollow_fd < 0 && nofollow_err == ELOOP &&
             saw_file && saw_link);
  if (!ok) {
    std::ostringstream os;
    os << "wr=" << wr << " st_size=" << st.st_size
       << " isreg=" << S_ISREG(st.st_mode) << " islnk=" << S_ISLNK(lst.st_mode)
       << " nofollow_err=" << nofollow_err << " dirent=" << saw_file << "/" << saw_link;
    return {"bionic:stat-and-dirent-layout", "FAIL", os.str()};
  }
  std::ostringstream os;
  os << "sizeof_stat=" << sizeof(struct stat) << " st_size=" << st.st_size
     << " O_NOFOLLOW=ELOOP dirent=OK";
  return {"bionic:stat-and-dirent-layout", "PASS", os.str()};
}

// ---- 7. sigaction / sigset_t / pthread_sigmask -----------------------------

static volatile sig_atomic_t g_sig_count = 0;
static volatile sig_atomic_t g_sig_num = 0;

void SigUsr1Handler(int sig, siginfo_t* info, void*) {
  g_sig_count = g_sig_count + 1;
  g_sig_num = info ? info->si_signo : sig;
}

ContractLine CheckSignalsAndSigset() {
  g_sig_count = 0;
  g_sig_num = 0;

  // Use SIGUSR2 (ART reserves SIGUSR1 for GC/checkpoint handling on managed threads).
  const int kSig = SIGUSR2;
  struct sigaction sa;
  memset(&sa, 0, sizeof(sa));
  sa.sa_sigaction = SigUsr1Handler;
  sa.sa_flags = SA_SIGINFO;
  sigemptyset(&sa.sa_mask);
  struct sigaction old_sa;
  if (sigaction(kSig, &sa, &old_sa) != 0) {
    return {"bionic:signals-and-sigset", "FAIL", "sigaction(SIGUSR2) failed"};
  }

  sigset_t set, prev;
  sigemptyset(&set);
  sigaddset(&set, kSig);
  bool ismem = (sigismember(&set, kSig) == 1 && sigismember(&set, SIGUSR1) == 0);
  pthread_sigmask(SIG_BLOCK, &set, &prev);
  pthread_kill(pthread_self(), kSig);
  int while_blocked = g_sig_count;
  pthread_sigmask(SIG_UNBLOCK, &set, nullptr);
  int after_unblock = g_sig_count;
  int got_num = g_sig_num;
  pthread_sigmask(SIG_SETMASK, &prev, nullptr);
  sigaction(kSig, &old_sa, nullptr);

  if (!ismem || while_blocked != 0 || after_unblock != 1 || got_num != kSig) {
    std::ostringstream os;
    os << "ismem=" << ismem << " blocked=" << while_blocked
       << " unblocked=" << after_unblock << " signo=" << got_num;
    return {"bionic:signals-and-sigset", "FAIL", os.str()};
  }
  std::ostringstream os;
  os << "sizeof_sigset=" << sizeof(sigset_t) << " blocked=0 delivered=1 signo=" << got_num;
  return {"bionic:signals-and-sigset", "PASS", os.str()};
}

// ---- 8. fortify string helpers & libm IEEE-754 -----------------------------

int CmpInt(const void* a, const void* b) {
  int ia = *static_cast<const int*>(a);
  int ib = *static_cast<const int*>(b);
  return (ia > ib) - (ia < ib);
}

ContractLine CheckFortifyStringMath() {
  char buf[8];
  size_t c = strlcpy(buf, "abcdefghij", sizeof(buf));
  char cat[12] = "hi:";
  size_t l = strlcat(cat, "westlake", sizeof(cat));
  const char* hay = "abc/def/ghi";
  const void* slash = memrchr(hay, '/', strlen(hay));
  int arr[5] = {42, -3, 7, 0, 19};
  qsort(arr, 5, sizeof(int), CmpInt);

  double fma_val = fma(2.0, 3.0, 4.0);
  double pi = atan2(0.0, -1.0);
  bool math_ok = (fabs(fma_val - 10.0) < 1e-12 &&
                  isnan(NAN) &&
                  copysign(1.0, -0.0) < 0.0 &&
                  fabs(pi - 3.141592653589793) < 1e-12);
  bool str_ok = (c == 10 && strcmp(buf, "abcdefg") == 0 &&
                 l == 11 && strcmp(cat, "hi:westlake") == 0 &&
                 slash == hay + 7 &&
                 arr[0] == -3 && arr[4] == 42);
  if (!str_ok || !math_ok) {
    return {"bionic:fortify-string-math", "FAIL", "string/qsort/libm check mismatch"};
  }
  return {"bionic:fortify-string-math", "PASS",
          "strlcpy=OK strlcat=OK memrchr=OK qsort=OK libm=OK"};
}

// ---- 9. dlopen / dladdr / dlerror / api-level ------------------------------

ContractLine CheckDlopenAndElfSymbols() {
  void* self = dlopen(nullptr, RTLD_NOW);
  if (!self) {
    return {"bionic:dlopen-and-elf-symbols", "FAIL", "dlopen(NULL) failed"};
  }
  void* missing = dlsym(self, "wl_definitely_missing_symbol_12345");
  const char* err1 = dlerror();
  const char* err2 = dlerror();
  dlclose(self);

  Dl_info info;
  memset(&info, 0, sizeof(info));
  int dlr = dladdr(reinterpret_cast<void*>(&CheckDlopenAndElfSymbols), &info);
  int api = android_get_device_api_level();

  if (missing != nullptr || !err1 || err2 != nullptr || dlr == 0 || !info.dli_fbase || api < 28) {
    std::ostringstream os;
    os << "dladdr=" << dlr << " err1=" << (err1 ? "set" : "null")
       << " err2=" << (err2 ? "set" : "null") << " api=" << api;
    return {"bionic:dlopen-and-elf-symbols", "FAIL", os.str()};
  }
  std::ostringstream os;
  os << "dladdr=OK dlerror_clear=OK api_level=" << api;
  return {"bionic:dlopen-and-elf-symbols", "PASS", os.str()};
}

// ---- 9b. RC-39: generic /system/lib64/<ndk>.so -> /system/android/lib64 remap ----

ContractLine CheckSystemLib64NdkRemap() {
  void* h_android = dlopen("/system/lib64/libandroid.so", RTLD_NOW);
  if (!h_android) {
    const char* err = dlerror();
    return {"bionic:system-lib64-ndk-remap", "FAIL",
            std::string("dlopen(/system/lib64/libandroid.so) failed: ") + (err ? err : "null")};
  }
  void* sym = dlsym(h_android, "AAssetManager_fromJava");
  dlclose(h_android);
  if (!sym) {
    return {"bionic:system-lib64-ndk-remap", "FAIL",
            "dlsym(libandroid.so, AAssetManager_fromJava) returned null"};
  }
  void* h_egl = dlopen("/system/lib64/libEGL.so", RTLD_NOW);
  if (!h_egl) {
    const char* err = dlerror();
    return {"bionic:system-lib64-ndk-remap", "FAIL",
            std::string("dlopen(/system/lib64/libEGL.so) failed: ") + (err ? err : "null")};
  }
  dlclose(h_egl);
  void* h_missing = dlopen("/system/lib64/libwestlake_nonexistent_rc39.so", RTLD_NOW);
  if (h_missing != nullptr) {
    dlclose(h_missing);
    return {"bionic:system-lib64-ndk-remap", "FAIL", "nonexistent lib unexpectedly opened"};
  }
  dlerror();  // clear expected error
  return {"bionic:system-lib64-ndk-remap", "PASS",
          "libandroid.so(AAssetManager_fromJava)=OK libEGL.so=OK missing=NULL"};
}

// ---- 10. epoll / eventfd / pipe2 O_CLOEXEC ---------------------------------

ContractLine CheckEpollEventfdPipe() {
  int pfd[2] = {-1, -1};
  if (pipe2(pfd, O_CLOEXEC | O_NONBLOCK) != 0) {
    return {"bionic:epoll-eventfd-pipe-fds", "FAIL", "pipe2 failed"};
  }
  int pflags = fcntl(pfd[0], F_GETFD);
  int pmode = fcntl(pfd[0], F_GETFL);
  close(pfd[0]);
  close(pfd[1]);

  int efd = eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK);
  int ep = epoll_create1(EPOLL_CLOEXEC);
  if (efd < 0 || ep < 0) {
    if (efd >= 0) close(efd);
    if (ep >= 0) close(ep);
    return {"bionic:epoll-eventfd-pipe-fds", "FAIL", "eventfd or epoll_create1 failed"};
  }
  struct epoll_event ev;
  memset(&ev, 0, sizeof(ev));
  ev.events = EPOLLIN;
  ev.data.fd = efd;
  int ctl = epoll_ctl(ep, EPOLL_CTL_ADD, efd, &ev);
  uint64_t sendv = 7;
  ssize_t w = write(efd, &sendv, sizeof(sendv));
  struct epoll_event out;
  int n = epoll_wait(ep, &out, 1, 200);
  uint64_t gotv = 0;
  ssize_t r = read(efd, &gotv, sizeof(gotv));
  int eflags = fcntl(ep, F_GETFD);
  close(efd);
  close(ep);

  bool ok = ((pflags & FD_CLOEXEC) != 0 && (pmode & O_NONBLOCK) != 0 &&
             (eflags & FD_CLOEXEC) != 0 && ctl == 0 && w == 8 && n == 1 &&
             out.data.fd == efd && r == 8 && gotv == 7);
  if (!ok) {
    std::ostringstream os;
    os << "cloexec=" << ((pflags & FD_CLOEXEC) != 0) << "/" << ((eflags & FD_CLOEXEC) != 0)
       << " epoll_n=" << n << " got=" << gotv;
    return {"bionic:epoll-eventfd-pipe-fds", "FAIL", os.str()};
  }
  return {"bionic:epoll-eventfd-pipe-fds", "PASS",
          "pipe2_cloexec=OK epoll_cloexec=OK eventfd=7"};
}

// ---- 11. RC-55: Concurrent in-process DNS resolver 64B heap integrity -----
// Regression ratchet for Bionic res_cache.c PendingReqInfo condvar UAF:
// under ANDROID_DNS_MODE=local, concurrent getaddrinfo() calls for identical
// hostnames raced pthread_cond_destroy()+free(ri) against waking waiters in
// pthread_cond_timedwait(), decrementing offset +8 of recycled 64-byte Scudo
// chunks by -1/-2 (corrupting ICU UVector::elements and BoringSSL bio_bio_st).
struct Rc55WorkerArgs {
  int id;
  std::atomic<int>* corrupt_count;
  std::atomic<bool>* stop_flag;
};

void* Rc55DnsWorker(void* arg) {
  auto* a = reinterpret_cast<Rc55WorkerArgs*>(arg);
  static const char* kHosts[] = {
      "rc55-a.invalid", "rc55-b.invalid", "rc55-c.invalid", "rc55-d.invalid",
  };
  for (int i = 0; i < 20; ++i) {
    struct addrinfo hints;
    memset(&hints, 0, sizeof(hints));
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    struct addrinfo* res = nullptr;
    // Deliberately collide identical hostnames across threads.
    int rc = getaddrinfo(kHosts[i % 4], "443", &hints, &res);
    if (rc == 0 && res != nullptr) freeaddrinfo(res);
  }
  return nullptr;
}

void* Rc55Heap64Checker(void* arg) {
  auto* a = reinterpret_cast<Rc55WorkerArgs*>(arg);
  constexpr uint64_t kMagic = 0x0000fffe12345670ULL;
  while (!a->stop_flag->load(std::memory_order_acquire)) {
    uint64_t* ptrs[32];
    for (int i = 0; i < 32; ++i) {
      ptrs[i] = reinterpret_cast<uint64_t*>(malloc(64));
      if (ptrs[i]) {
        ptrs[i][0] = kMagic;
        ptrs[i][1] = kMagic;  // chunk offset +8: exact PendingReqInfo.cond.waiters slot
        ptrs[i][2] = kMagic;
      }
    }
    usleep(500);
    for (int i = 0; i < 32; ++i) {
      if (ptrs[i]) {
        if (ptrs[i][1] != kMagic) {
          a->corrupt_count->fetch_add(1, std::memory_order_relaxed);
        }
        free(ptrs[i]);
      }
    }
  }
  return nullptr;
}

ContractLine CheckRc55DnsConcurrentHeapIntegrity() {
  std::atomic<int> corrupt{0};
  std::atomic<bool> stop{false};
  constexpr int kDnsThreads = 8;
  constexpr int kHeapThreads = 2;
  pthread_t dns_t[kDnsThreads];
  pthread_t heap_t[kHeapThreads];
  Rc55WorkerArgs dns_args[kDnsThreads];
  Rc55WorkerArgs heap_args[kHeapThreads];

  for (int i = 0; i < kHeapThreads; ++i) {
    heap_args[i] = {i, &corrupt, &stop};
    pthread_create(&heap_t[i], nullptr, Rc55Heap64Checker, &heap_args[i]);
  }
  for (int i = 0; i < kDnsThreads; ++i) {
    dns_args[i] = {i, &corrupt, &stop};
    pthread_create(&dns_t[i], nullptr, Rc55DnsWorker, &dns_args[i]);
  }
  for (int i = 0; i < kDnsThreads; ++i) pthread_join(dns_t[i], nullptr);
  stop.store(true, std::memory_order_release);
  for (int i = 0; i < kHeapThreads; ++i) pthread_join(heap_t[i], nullptr);

  int c = corrupt.load(std::memory_order_relaxed);
  std::ostringstream os;
  os << "dns_threads=" << kDnsThreads << " heap64_corrupt=" << c;
  return {"bionic:rc55-dns-concurrent-heap-integrity", c == 0 ? "PASS" : "FAIL", os.str()};
}

// ---- 12. Upstream curated bionic-unit-tests via gtest_mini -----------------

std::vector<std::string> SplitPatterns(const std::string& raw) {
  std::vector<std::string> out;
  size_t start = 0;
  while (start <= raw.size()) {
    size_t sep = raw.find_first_of(":,", start);
    if (sep == std::string::npos) {
      if (start < raw.size()) out.push_back(raw.substr(start));
      break;
    }
    if (sep > start) out.push_back(raw.substr(start, sep - start));
    start = sep + 1;
  }
  return out;
}

ContractLine RunUpstreamGtests(const std::string& exclude_csv) {
  const auto& reg = testing::Registry();
  if (reg.empty()) {
    return {"bionic:upstream-gtest", "ABSENT", "built without BIONIC_TESTS_DIR"};
  }
  auto excludes = SplitPatterns(exclude_csv);
  int passed = 0;
  int failed = 0;
  int skipped = 0;
  int excluded = 0;
  std::vector<std::string> failed_names;

  for (const auto& rec : reg) {
    std::string full = std::string(rec.suite) + "." + rec.name;
    if (testing::MatchAnyPattern(excludes, full)) {
      ++excluded;
      continue;
    }
    auto& st = testing::CurrentState();
    st.current_failed = false;
    st.current_skipped = false;
    st.messages.clear();
    rec.fn();
    if (st.current_failed) {
      ++failed;
      if (failed_names.size() < 8) {
        std::string item = full;
        if (!st.messages.empty()) item += "(" + st.messages[0] + ")";
        failed_names.push_back(item);
      }
    } else if (st.current_skipped) {
      ++skipped;
    } else {
      ++passed;
    }
  }

  std::ostringstream os;
  os << "total=" << reg.size() << " passed=" << passed << " failed=" << failed
     << " skipped=" << skipped << " excluded=" << excluded;
  if (!failed_names.empty()) {
    os << " failures=[";
    for (size_t i = 0; i < failed_names.size(); ++i) {
      if (i) os << "; ";
      os << failed_names[i];
    }
    os << "]";
  }
  return {"bionic:upstream-gtest", failed == 0 ? "PASS" : "FAIL", os.str()};
}

}  // namespace

extern "C" {

JNIEXPORT void JNICALL
Java_org_westlake_probe_bionic_MainActivity_nativeResetCounter(JNIEnv*, jclass) {
  g_sync_native_counter = 0;
}

JNIEXPORT jint JNICALL
Java_org_westlake_probe_bionic_MainActivity_nativeLockedIncrement(JNIEnv*, jclass) {
  int next = g_sync_native_counter + 1;
  if ((next & 63) == 0) sched_yield();
  g_sync_native_counter = next;
  return g_sync_native_counter;
}

JNIEXPORT jint JNICALL
Java_org_westlake_probe_bionic_MainActivity_nativeReadCounter(JNIEnv*, jclass) {
  return g_sync_native_counter;
}

JNIEXPORT jstring JNICALL
Java_org_westlake_probe_bionic_MainActivity_runNativeContracts(
    JNIEnv* env, jclass, jstring jcache_dir, jstring jexclude_csv) {
  const char* c_cache = jcache_dir ? env->GetStringUTFChars(jcache_dir, nullptr) : "/data/local/tmp";
  const char* c_excl = jexclude_csv ? env->GetStringUTFChars(jexclude_csv, nullptr) : "";
  std::string cache_dir = c_cache ? c_cache : "/data/local/tmp";
  std::string exclude_csv = c_excl ? c_excl : "";
  if (jcache_dir && c_cache) env->ReleaseStringUTFChars(jcache_dir, c_cache);
  if (jexclude_csv && c_excl) env->ReleaseStringUTFChars(jexclude_csv, c_excl);

  std::vector<ContractLine> results;
  results.push_back(CheckErrnoAndStrerror());
  results.push_back(CheckAddrinfoAndNetdb());
  results.push_back(CheckStdioAndSF());
  results.push_back(CheckPthreadTlsAndSync());
  results.push_back(CheckSysconfAndLimits());
  results.push_back(CheckStatAndDirent(cache_dir));
  results.push_back(CheckSignalsAndSigset());
  results.push_back(CheckFortifyStringMath());
  results.push_back(CheckDlopenAndElfSymbols());
  results.push_back(CheckSystemLib64NdkRemap());
  results.push_back(CheckEpollEventfdPipe());
  results.push_back(CheckRc55DnsConcurrentHeapIntegrity());
  results.push_back(RunUpstreamGtests(exclude_csv));

  std::ostringstream out;
  for (const auto& r : results) {
    out << r.name << "\t" << r.outcome << "\t" << r.detail << "\n";
  }
  return env->NewStringUTF(out.str().c_str());
}

}  // extern "C"
