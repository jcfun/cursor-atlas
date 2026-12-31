#pragma once
#include <windows.h>

// Keep these values in sync with packaging/AppxManifest.xml and project_info.py.
inline constexpr wchar_t PackageName[] = L"LyYuyanyun.CursorAtlas.DesktopMenu.Unsigned";
inline constexpr wchar_t PackagePublisher[] =
    L"CN=Luoyuyanyun Cursor Atlas, OID.2.25.311729368913984317654407730594956997722=1";

// {93EFCE33-3454-4D3E-B641-8FB6F1CAB973}
inline constexpr GUID CommandClsid{0x93efce33, 0x3454, 0x4d3e, {0xb6, 0x41, 0x8f, 0xb6, 0xf1, 0xca, 0xb9, 0x73}};
