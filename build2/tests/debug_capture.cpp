// Minimal Windows OutputDebugString capture runner for Stage 4 verification.
#include <windows.h>

#include <iostream>
#include <string>
#include <vector>

namespace {

std::wstring quote(const std::wstring& value) {
  std::wstring out = L"\"";
  size_t slashes = 0;
  for (wchar_t c : value) {
    if (c == L'\\') {
      ++slashes;
    } else if (c == L'\"') {
      out.append(slashes * 2 + 1, L'\\');
      out += c;
      slashes = 0;
    } else {
      out.append(slashes, L'\\');
      slashes = 0;
      out += c;
    }
  }
  out.append(slashes * 2, L'\\');
  out += L'\"';
  return out;
}

void write_utf8(HANDLE file, const std::string& text) {
  DWORD written = 0;
  WriteFile(file, text.data(), static_cast<DWORD>(text.size()), &written, nullptr);
}

}  // namespace

int wmain(int argc, wchar_t** argv) {
  if (argc < 3) {
    std::cerr << "usage: stage4-debug-capture.exe LOG.txt PROGRAM [ARGS...]\n";
    return 2;
  }
  std::wstring command;
  for (int i = 2; i < argc; ++i) {
    if (!command.empty()) command += L' ';
    command += quote(argv[i]);
  }
  HANDLE log = CreateFileW(argv[1], GENERIC_WRITE, FILE_SHARE_READ, nullptr, CREATE_ALWAYS,
                           FILE_ATTRIBUTE_NORMAL, nullptr);
  if (log == INVALID_HANDLE_VALUE) return 2;
  STARTUPINFOW startup{sizeof(startup)};
  PROCESS_INFORMATION process{};
  if (!CreateProcessW(nullptr, command.data(), nullptr, nullptr, FALSE,
                      DEBUG_ONLY_THIS_PROCESS | CREATE_UNICODE_ENVIRONMENT, nullptr, nullptr,
                      &startup, &process)) {
    CloseHandle(log);
    return 2;
  }
  DWORD exit_code = 1;
  bool running = true;
  while (running) {
    DEBUG_EVENT event{};
    if (!WaitForDebugEvent(&event, INFINITE)) break;
    if (event.dwDebugEventCode == OUTPUT_DEBUG_STRING_EVENT) {
      const auto& info = event.u.DebugString;
      const size_t unit = info.fUnicode ? sizeof(wchar_t) : sizeof(char);
      std::vector<unsigned char> buffer(static_cast<size_t>(info.nDebugStringLength) * unit);
      SIZE_T read = 0;
      if (!buffer.empty() && ReadProcessMemory(process.hProcess, info.lpDebugStringData, buffer.data(),
                                                buffer.size(), &read) && read > 0) {
        // nDebugStringLength includes the terminating null; do not write it into the UTF-8 log.
        if (info.fUnicode && read >= sizeof(wchar_t) &&
            reinterpret_cast<const wchar_t*>(buffer.data())[read / sizeof(wchar_t) - 1] == L'\0')
          read -= sizeof(wchar_t);
        if (!info.fUnicode && buffer[read - 1] == 0) --read;
        std::string line;
        if (info.fUnicode) {
          const auto* wide = reinterpret_cast<const wchar_t*>(buffer.data());
          const int count = WideCharToMultiByte(CP_UTF8, 0, wide, static_cast<int>(read / sizeof(wchar_t)),
                                                nullptr, 0, nullptr, nullptr);
          line.resize(count > 0 ? count : 0);
          if (count > 0)
            WideCharToMultiByte(CP_UTF8, 0, wide, static_cast<int>(read / sizeof(wchar_t)),
                                line.data(), count, nullptr, nullptr);
        } else {
          line.assign(reinterpret_cast<const char*>(buffer.data()), read);
        }
        write_utf8(log, line);
        if (line.empty() || line.back() != '\n') write_utf8(log, "\n");
      }
    } else if (event.dwDebugEventCode == EXIT_PROCESS_DEBUG_EVENT) {
      exit_code = event.u.ExitProcess.dwExitCode;
      running = false;
    }
    ContinueDebugEvent(event.dwProcessId, event.dwThreadId, DBG_CONTINUE);
  }
  CloseHandle(process.hThread);
  CloseHandle(process.hProcess);
  CloseHandle(log);
  return static_cast<int>(exit_code);
}
