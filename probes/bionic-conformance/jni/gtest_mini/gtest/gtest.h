#ifndef WESTLAKE_GTEST_MINI_H_
#define WESTLAKE_GTEST_MINI_H_

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <sstream>
#include <string>
#include <unistd.h>
#include <vector>

namespace testing {

struct TestRecord {
  const char* suite;
  const char* name;
  void (*fn)();
};

struct TestFailure {
  std::string message;
};

struct RunState {
  bool current_failed = false;
  bool current_skipped = false;
  std::vector<std::string> messages;
};

inline std::vector<TestRecord>& Registry() {
  static std::vector<TestRecord> reg;
  return reg;
}

inline RunState& CurrentState() {
  static RunState st;
  return st;
}

inline void RecordFailure(const char* file, int line, const std::string& msg) {
  CurrentState().current_failed = true;
  if (CurrentState().messages.size() < 4) {
    std::ostringstream os;
    os << file << ":" << line << " " << msg;
    CurrentState().messages.push_back(os.str());
  }
}

struct Registrar {
  Registrar(const char* suite, const char* name, void (*fn)()) {
    Registry().push_back(TestRecord{suite, name, fn});
  }
};

struct VoidStream {
  template <typename T>
  VoidStream& operator<<(const T&) {
    return *this;
  }
  VoidStream& operator<<(std::ostream& (*)(std::ostream&)) {
    return *this;
  }
};

struct FailureStream {
  const char* file;
  int line;
  std::ostringstream os;
  FailureStream(const char* f, int l, const std::string& init) : file(f), line(l) {
    os << init;
  }
  ~FailureStream() {
    RecordFailure(file, line, os.str());
  }
  template <typename T>
  FailureStream& operator<<(const T& v) {
    os << v;
    return *this;
  }
  FailureStream& operator<<(std::ostream& (*manip)(std::ostream&)) {
    os << manip;
    return *this;
  }
};

struct AssertVoidify {
  void operator=(const FailureStream&) const {}
};

struct SkipVoidify {
  void operator=(const VoidStream&) const {
    CurrentState().current_skipped = true;
  }
};

class Test {
 public:
  virtual ~Test() = default;
  virtual void SetUp() {}
  virtual void TearDown() {}
  virtual void TestBody() = 0;
};

inline bool MatchWildcard(const char* pat, const char* str) {
  while (*pat) {
    if (*pat == '*') {
      ++pat;
      if (!*pat) return true;
      for (const char* s = str; *s; ++s) {
        if (MatchWildcard(pat, s)) return true;
      }
      return false;
    }
    if (*pat == '?') {
      if (!*str) return false;
      ++pat;
      ++str;
      continue;
    }
    if (*pat != *str) return false;
    ++pat;
    ++str;
  }
  return *str == '\0';
}

inline bool MatchAnyPattern(const std::vector<std::string>& patterns, const std::string& full_name) {
  for (const auto& p : patterns) {
    if (!p.empty() && MatchWildcard(p.c_str(), full_name.c_str())) return true;
  }
  return false;
}

}  // namespace testing

#define TEST(suite, name)                                                           \
  static void wl_gtest_##suite##_##name();                                          \
  static ::testing::Registrar wl_gtest_reg_##suite##_##name(#suite, #name,          \
                                                            wl_gtest_##suite##_##name); \
  static void wl_gtest_##suite##_##name()

#define GTEST_SKIP() return ::testing::SkipVoidify() = ::testing::VoidStream()

#define WL_GTEST_FAIL_MSG(msg) ::testing::FailureStream(__FILE__, __LINE__, msg)
#define WL_GTEST_FATAL(msg) return ::testing::AssertVoidify() = WL_GTEST_FAIL_MSG(msg)

#define EXPECT_TRUE(cond) \
  if ((cond)) ; else WL_GTEST_FAIL_MSG("EXPECT_TRUE(" #cond ") failed ")
#define ASSERT_TRUE(cond) \
  if ((cond)) ; else WL_GTEST_FATAL("ASSERT_TRUE(" #cond ") failed ")
#define EXPECT_FALSE(cond) \
  if (!(cond)) ; else WL_GTEST_FAIL_MSG("EXPECT_FALSE(" #cond ") failed ")
#define ASSERT_FALSE(cond) \
  if (!(cond)) ; else WL_GTEST_FATAL("ASSERT_FALSE(" #cond ") failed ")

#define WL_GTEST_CMP_EXPECT(a, b, op, name) \
  if (((a) op (b))) ; else WL_GTEST_FAIL_MSG(name "(" #a ", " #b ") failed ")
#define WL_GTEST_CMP_ASSERT(a, b, op, name) \
  if (((a) op (b))) ; else WL_GTEST_FATAL(name "(" #a ", " #b ") failed ")

#define EXPECT_EQ(a, b) WL_GTEST_CMP_EXPECT(a, b, ==, "EXPECT_EQ")
#define ASSERT_EQ(a, b) WL_GTEST_CMP_ASSERT(a, b, ==, "ASSERT_EQ")
#define EXPECT_NE(a, b) WL_GTEST_CMP_EXPECT(a, b, !=, "EXPECT_NE")
#define ASSERT_NE(a, b) WL_GTEST_CMP_ASSERT(a, b, !=, "ASSERT_NE")
#define EXPECT_LT(a, b) WL_GTEST_CMP_EXPECT(a, b, <, "EXPECT_LT")
#define ASSERT_LT(a, b) WL_GTEST_CMP_ASSERT(a, b, <, "ASSERT_LT")
#define EXPECT_LE(a, b) WL_GTEST_CMP_EXPECT(a, b, <=, "EXPECT_LE")
#define ASSERT_LE(a, b) WL_GTEST_CMP_ASSERT(a, b, <=, "ASSERT_LE")
#define EXPECT_GT(a, b) WL_GTEST_CMP_EXPECT(a, b, >, "EXPECT_GT")
#define ASSERT_GT(a, b) WL_GTEST_CMP_ASSERT(a, b, >, "ASSERT_GT")
#define EXPECT_GE(a, b) WL_GTEST_CMP_EXPECT(a, b, >=, "EXPECT_GE")
#define ASSERT_GE(a, b) WL_GTEST_CMP_ASSERT(a, b, >=, "ASSERT_GE")

#define EXPECT_STREQ(a, b)                                                          \
  if (!(((a) == nullptr) != ((b) == nullptr) ||                                     \
        ((a) != nullptr && std::strcmp((a), (b)) != 0))) ;                          \
  else WL_GTEST_FAIL_MSG("EXPECT_STREQ(" #a ", " #b ") failed ")
#define ASSERT_STREQ(a, b)                                                          \
  if (!(((a) == nullptr) != ((b) == nullptr) ||                                     \
        ((a) != nullptr && std::strcmp((a), (b)) != 0))) ;                          \
  else WL_GTEST_FATAL("ASSERT_STREQ(" #a ", " #b ") failed ")
#define EXPECT_STRNE(a, b)                                                          \
  if (!((a) != nullptr && (b) != nullptr && std::strcmp((a), (b)) == 0)) ;          \
  else WL_GTEST_FAIL_MSG("EXPECT_STRNE(" #a ", " #b ") failed ")
#define ASSERT_STRNE(a, b)                                                          \
  if (!((a) != nullptr && (b) != nullptr && std::strcmp((a), (b)) == 0)) ;          \
  else WL_GTEST_FATAL("ASSERT_STRNE(" #a ", " #b ") failed ")

#define EXPECT_FLOAT_EQ(a, b) \
  if (std::fabs((a) - (b)) <= 1e-5f) ; else WL_GTEST_FAIL_MSG("EXPECT_FLOAT_EQ failed ")
#define EXPECT_DOUBLE_EQ(a, b) \
  if (std::fabs((a) - (b)) <= 1e-9) ; else WL_GTEST_FAIL_MSG("EXPECT_DOUBLE_EQ failed ")

#define ADD_FAILURE() WL_GTEST_FAIL_MSG("ADD_FAILURE() ")
#define FAIL() WL_GTEST_FATAL("FAIL() ")
#define SUCCEED() ::testing::VoidStream()
#define SCOPED_TRACE(x) ((void)(x))

#endif  // WESTLAKE_GTEST_MINI_H_
