# Third-party notice

The Windows 11 packaged `IExplorerCommand` layout and the optional
primary-menu placement helper follow the public Microsoft Learn documentation
and were adapted from:

- **windows11-context-menu-lab** by Hakana Sora
  (https://github.com/hakanasora/windows11-context-menu-lab), MIT License.

The project-specific package name, publisher marker, CLSID, executable path,
Chinese menu text, icon and launch argument were replaced for Cursor Atlas.
The optional placement helper uses undocumented `Windows.Internal` interfaces;
that is isolated in `advanced/MenuPlacement.cpp` and is not required to build
or register the basic context-menu command.
