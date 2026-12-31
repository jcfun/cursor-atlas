// Optional primary-menu placement helper for recent Windows 11 builds.
// Adapted from the MIT-licensed windows11-context-menu-lab / Windows Theme
// Switcher experiment. These Windows.Internal interfaces are undocumented and
// may change; failure never prevents the registered command from existing.
#include "../src/Identity.h"
#include "Preference.h"
#include <inspectable.h>
#include <roapi.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Foundation.Collections.h>
#include <winrt/Windows.ApplicationModel.h>
#include <winrt/Windows.Management.Deployment.h>
#include <iostream>
#include <string>

namespace {
struct __declspec(uuid("80ed7316-dd8a-5f02-8f7a-224314683792")) Settings2 : IInspectable {
    virtual HRESULT STDMETHODCALLTYPE ExtensionSettings(IUnknown** out) = 0;
};
struct ExtensionVector : IInspectable {
    virtual HRESULT STDMETHODCALLTYPE GetAt(UINT32 index, IUnknown** out) = 0;
    virtual HRESULT STDMETHODCALLTYPE Size(UINT32* out) = 0;
};
struct __declspec(uuid("bd5cdd78-d7e0-528d-8a83-002cb9c6309a")) ExtensionSetting : IInspectable {
    virtual HRESULT STDMETHODCALLTYPE DisplayName(HSTRING* out) = 0;
    virtual HRESULT STDMETHODCALLTYPE PackageFullName(HSTRING* out) = 0;
    virtual HRESULT STDMETHODCALLTYPE Logo(IInspectable** out) = 0;
    virtual HRESULT STDMETHODCALLTYPE Enabled(BYTE* out) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetEnabled(BYTE value) = 0;
};

int Run(const std::wstring& action) {
    using namespace winrt;
    using namespace winrt::Windows::Management::Deployment;
    using namespace winrt::Windows::ApplicationModel;
    Package selected{nullptr};
    for (const auto& package : PackageManager{}.FindPackagesForUser(L"")) {
        const auto id = package.Id();
        if (id.Name() == PackageName && id.Publisher() == PackagePublisher) {
            selected = package;
            break;
        }
    }
    if (!selected) {
        std::wcerr << L"The Cursor Atlas menu package is not registered for this user.\n";
        return 22;
    }
    const auto id = selected.Id();
    const auto family = std::wstring(id.FamilyName());
    const auto key = L"Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\ContextMenu\\Preferences\\extensions\\" + family;
    if (action == L"initialize" && HasExplicitChoice(HKEY_CURRENT_USER, key.c_str())) {
        std::wcout << L"Existing choice preserved; no setting changed.\n";
        return 0;
    }
    const hstring runtime = L"Windows.Internal.Shell.FileExplorer.ContextMenu.FileExplorerContextMenuSettings";
    com_ptr<IInspectable> instance;
    const auto hr = RoActivateInstance(static_cast<HSTRING>(get_abi(runtime)), instance.put());
    if (FAILED(hr)) {
        std::wcerr << L"This Windows build does not expose the primary-menu settings API.\n";
        return 20;
    }
    auto settings = instance.try_as<Settings2>();
    if (!settings) {
        std::wcerr << L"The expected primary-menu settings interface is unavailable.\n";
        return 20;
    }
    com_ptr<IUnknown> rawList;
    check_hresult(settings->ExtensionSettings(rawList.put()));
    auto* list = reinterpret_cast<ExtensionVector*>(rawList.get());
    UINT32 count{};
    check_hresult(list->Size(&count));
    if (count > 10000) throw_hresult(E_UNEXPECTED);
    for (UINT32 i = 0; i < count; ++i) {
        com_ptr<IUnknown> raw;
        check_hresult(list->GetAt(i, raw.put()));
        auto item = raw.try_as<ExtensionSetting>();
        if (!item) continue;
        hstring full;
        check_hresult(item->PackageFullName(reinterpret_cast<HSTRING*>(put_abi(full))));
        if (full != id.FullName()) continue;
        BYTE value{};
        check_hresult(item->Enabled(&value));
        std::wcout << L"Before: " << static_cast<unsigned>(value) << L"\n";
        if (action != L"read") {
            const BYTE desired = action == L"disable" ? FALSE : TRUE;
            check_hresult(item->SetEnabled(desired));
            check_hresult(item->Enabled(&value));
            if (value != desired) return 21;
        }
        std::wcout << L"Enabled: " << static_cast<unsigned>(value) << L"\n";
        return 0;
    }
    std::wcerr << L"The settings list does not contain this package.\n";
    return 22;
}
}  // namespace

int wmain(int count, wchar_t** args) {
    if (count != 2 || (std::wstring(args[1]) != L"read" && std::wstring(args[1]) != L"initialize" &&
                       std::wstring(args[1]) != L"enable" && std::wstring(args[1]) != L"disable")) {
        std::wcerr << L"Usage: CursorAtlasMenuPlacement read|initialize|enable|disable\n";
        return 2;
    }
    try {
        winrt::init_apartment(winrt::apartment_type::single_threaded);
        return Run(args[1]);
    } catch (const winrt::hresult_error& error) {
        std::wcerr << error.message().c_str() << L"\n";
        return 21;
    } catch (...) {
        return 21;
    }
}
