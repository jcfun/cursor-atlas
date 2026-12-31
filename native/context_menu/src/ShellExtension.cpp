// Native Windows 11 desktop-background context menu command for Cursor Atlas.
// Architecture follows Microsoft's packaged IExplorerCommand guidance and the
// MIT-licensed windows11-context-menu-lab reference; see THIRD_PARTY_NOTICES.md.
#include "Identity.h"
#include <shobjidl.h>
#include <shlwapi.h>
#include <atomic>
#include <filesystem>
#include <string>
#include <system_error>

namespace {
HINSTANCE module{};
std::atomic<long> objects{}, locks{};

std::wstring SiblingExecutable() {
    std::wstring path(32768, L'\0');
    const auto length = GetModuleFileNameW(module, path.data(), static_cast<DWORD>(path.size()));
    if (!length) throw std::system_error(static_cast<int>(GetLastError()), std::system_category());
    if (length == path.size()) throw std::system_error(ERROR_INSUFFICIENT_BUFFER, std::system_category());
    path.resize(length);
    return (std::filesystem::path(path).parent_path() / L"CursorAtlas.exe").wstring();
}

class SwitchSkinCommand final : public IExplorerCommand {
    std::atomic<ULONG> refs_{1};
    const std::wstring executable_{SiblingExecutable()};
public:
    SwitchSkinCommand() { ++objects; }
    ~SwitchSkinCommand() { --objects; }
    IFACEMETHODIMP QueryInterface(REFIID id, void** out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        if (id == IID_IUnknown || id == __uuidof(IExplorerCommand)) *out = static_cast<IExplorerCommand*>(this);
        if (!*out) return E_NOINTERFACE;
        AddRef();
        return S_OK;
    }
    IFACEMETHODIMP_(ULONG) AddRef() override { return ++refs_; }
    IFACEMETHODIMP_(ULONG) Release() override {
        const auto remaining = --refs_;
        if (!remaining) delete this;
        return remaining;
    }
    IFACEMETHODIMP GetTitle(IShellItemArray*, PWSTR* out) override {
        if (!out) return E_POINTER;
        return SHStrDupW(L"切换光标皮肤", out);
    }
    IFACEMETHODIMP GetIcon(IShellItemArray*, PWSTR* out) override {
        if (!out) return E_POINTER;
        // The external app EXE is installed beside this DLL by the installer.
        const std::wstring icon = std::filesystem::path(executable_).wstring() + L",0";
        return SHStrDupW(icon.c_str(), out);
    }
    IFACEMETHODIMP GetToolTip(IShellItemArray*, PWSTR* out) override {
        if (!out) return E_POINTER;
        return SHStrDupW(L"打开光标图鉴，快速切换鼠标指针皮肤", out);
    }
    IFACEMETHODIMP GetCanonicalName(GUID* out) override {
        if (!out) return E_POINTER;
        *out = CommandClsid;
        return S_OK;
    }
    IFACEMETHODIMP GetState(IShellItemArray*, BOOL, EXPCMDSTATE* out) override {
        if (!out) return E_POINTER;
        *out = ECS_ENABLED;
        return S_OK;
    }
    IFACEMETHODIMP GetFlags(EXPCMDFLAGS* out) override {
        if (!out) return E_POINTER;
        *out = ECF_DEFAULT;
        return S_OK;
    }
    IFACEMETHODIMP EnumSubCommands(IEnumExplorerCommand** out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        return E_NOTIMPL;
    }
    IFACEMETHODIMP Invoke(IShellItemArray*, IBindCtx*) override {
        try {
            // Only the menu click starts a short-lived launcher. The Python app
            // either opens in skin-switch mode or wakes its existing window.
            std::wstring args = L"\"" + executable_ + L"\" --switch-skin";
            STARTUPINFOW startup{sizeof(startup)};
            PROCESS_INFORMATION process{};
            if (!CreateProcessW(executable_.c_str(), args.data(), nullptr, nullptr, FALSE, 0,
                                nullptr, nullptr, &startup, &process)) {
                return HRESULT_FROM_WIN32(GetLastError());
            }
            CloseHandle(process.hThread);
            CloseHandle(process.hProcess);
            return S_OK;
        } catch (const std::bad_alloc&) {
            return E_OUTOFMEMORY;
        } catch (...) {
            return E_FAIL;
        }
    }
};

class Factory final : public IClassFactory {
    std::atomic<ULONG> refs_{1};
public:
    Factory() { ++objects; }
    ~Factory() { --objects; }
    IFACEMETHODIMP QueryInterface(REFIID id, void** out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        if (id == IID_IUnknown || id == IID_IClassFactory) *out = static_cast<IClassFactory*>(this);
        if (!*out) return E_NOINTERFACE;
        AddRef();
        return S_OK;
    }
    IFACEMETHODIMP_(ULONG) AddRef() override { return ++refs_; }
    IFACEMETHODIMP_(ULONG) Release() override {
        const auto remaining = --refs_;
        if (!remaining) delete this;
        return remaining;
    }
    IFACEMETHODIMP CreateInstance(IUnknown* outer, REFIID id, void** out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        if (outer) return CLASS_E_NOAGGREGATION;
        try {
            auto* command = new SwitchSkinCommand;
            const auto hr = command->QueryInterface(id, out);
            command->Release();
            return hr;
        } catch (const std::bad_alloc&) {
            return E_OUTOFMEMORY;
        } catch (const std::system_error& error) {
            return HRESULT_FROM_WIN32(error.code().value());
        } catch (...) {
            return E_FAIL;
        }
    }
    IFACEMETHODIMP LockServer(BOOL lock) override {
        if (lock) {
            ++locks;
        } else {
            long n = locks.load();
            while (n > 0 && !locks.compare_exchange_weak(n, n - 1)) {}
        }
        return S_OK;
    }
};
}  // namespace

extern "C" HRESULT __stdcall DllGetClassObject(REFCLSID clsid, REFIID id, void** out) {
    if (!out) return E_POINTER;
    *out = nullptr;
    if (clsid != CommandClsid) return CLASS_E_CLASSNOTAVAILABLE;
    try {
        auto* factory = new Factory;
        const auto hr = factory->QueryInterface(id, out);
        factory->Release();
        return hr;
    } catch (...) {
        return E_OUTOFMEMORY;
    }
}

extern "C" HRESULT __stdcall DllCanUnloadNow() {
    return objects.load() || locks.load() ? S_FALSE : S_OK;
}

BOOL WINAPI DllMain(HINSTANCE handle, DWORD reason, void*) {
    if (reason == DLL_PROCESS_ATTACH) module = handle;
    return TRUE;
}
