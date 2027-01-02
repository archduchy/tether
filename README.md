# Tether

See and control this PC from your phone, over your own Wi-Fi. No app on the phone is needed.

Use Tether only on a PC that nobody but you uses, or when everybody who uses that PC knows that Tether is on and has said yes. Owning the PC is not enough. Watching somebody without their knowledge is a crime in many countries. Whoever has the code can see and control this PC: never share it, use it only on a network you trust, and never open Tether's port in your router.

The version number is in `version.json`.

## Needs

Windows 10 or 11, Python 3.10 to 3.13, the packages in `requirements.txt` (kept in its own `.venv`).

The window is one shared program (Electron) that all the apps use. It is too big for GitHub, so it is not in here. The easiest way to get it is the `overarch-suite` repository, whose `setup.py` fetches it. With this repository alone: put it in a folder next to the `overarch` repository, then unpack `electron-v45.7.0-win32-x64.zip` from Electron's releases page into `overarch/shell/runtime` and copy `overarch/shell/program` to `overarch/shell/runtime/resources/app`.

## Start

```
"Start PhoneRemote.bat"
pythonw Tether.pyw
```

Start the `.bat` once: it sets up the packages. PIN, code and certificates are made on each PC and never belong in a repository. Whoever has the code can use the PC, so give it to nobody. `PhoneRemote` was the first name of the app and lives on in some file names.

Before the first start it asks once whether everybody who uses this PC has agreed. Only addresses of the home network (or of a network the PC is in itself) get in. Windows shows a message each time a phone connects.

## Good to know

Personal data, settings, backups and built programs are left out on purpose. Parts made by others are named in `THIRD-PARTY-NOTICES.md`.

## Licence

Free to use, but not open source. You may install and use Tether. You may not change it, share it or use its code without archduchy's own permission: see [`LICENSE.txt`](LICENSE.txt). There is no warranty. Parts made by others keep their own licences (`THIRD-PARTY-NOTICES.md`).

Tether is independent: not made, sponsored, approved or supported by any other company named here. Other names belong to their owners and only say what is used or works together.
