#pragma once
#include <windows.h>
#include <winrt/base.h>

// Missing values allow first-run initialization; malformed choices are errors.
inline bool HasExplicitChoice(HKEY root, const wchar_t* path) {
    DWORD value{};
    DWORD size = sizeof(value);
    const auto error = RegGetValueW(root, path, L"Enabled", RRF_RT_REG_DWORD, nullptr, &value, &size);
    if (error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND) return false;
    winrt::check_hresult(HRESULT_FROM_WIN32(error));
    if (value > 1) winrt::throw_hresult(HRESULT_FROM_WIN32(ERROR_INVALID_DATA));
    return true;
}
