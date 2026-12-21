# Print the process names that are capturing from a microphone, one per line (nothing when idle).
# Called by monitor-mtg.sh. No admin rights needed.
#
# Since the 2026-12 Windows Update, ConsentStore (registry) no longer records mic usage,
# so list the Active sessions of the capture endpoints with the Core Audio API instead.
# Keep this file ASCII only: Windows PowerShell 5.1 reads a BOM-less file as the ANSI code page.
Add-Type @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator {
  int EnumAudioEndpoints(int dataFlow, int stateMask, out IMMDeviceCollection devices);
}

[Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceCollection {
  int GetCount(out int count);
  int Item(int index, out IMMDevice device);
}

[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice {
  int Activate(ref Guid iid, int clsCtx, IntPtr activationParams, [MarshalAs(UnmanagedType.IUnknown)] out object iface);
}

[Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionManager2 {
  int GetAudioSessionControl();
  int GetSimpleAudioVolume();
  int GetSessionEnumerator(out IAudioSessionEnumerator sessions);
}

[Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionEnumerator {
  int GetCount(out int count);
  int GetSession(int index, out IAudioSessionControl2 session);
}

// vtable order: IAudioSessionControl methods, then IAudioSessionControl2 methods up to GetProcessId
[Guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionControl2 {
  int GetState(out int state);
  int GetDisplayName();
  int SetDisplayName();
  int GetIconPath();
  int SetIconPath();
  int GetGroupingParam();
  int SetGroupingParam();
  int RegisterAudioSessionNotification();
  int UnregisterAudioSessionNotification();
  int GetSessionIdentifier();
  int GetSessionInstanceIdentifier();
  int GetProcessId(out uint pid);
}

[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
class MMDeviceEnumerator {}

public static class MicSessions {
  const int eCapture = 1;
  const int DEVICE_STATE_ACTIVE = 1;
  const int CLSCTX_ALL = 23;
  const int AudioSessionStateActive = 1;

  public static List<uint> ActivePids() {
    var pids = new List<uint>();
    var enumerator = (IMMDeviceEnumerator)new MMDeviceEnumerator();
    IMMDeviceCollection devices;
    enumerator.EnumAudioEndpoints(eCapture, DEVICE_STATE_ACTIVE, out devices);
    int deviceCount;
    devices.GetCount(out deviceCount);
    Guid iid = typeof(IAudioSessionManager2).GUID;

    // Skip only the device or session that fails (e.g. a headset unplugged mid-enumeration),
    // so one failure does not turn the whole poll into "mic idle".
    for (int d = 0; d < deviceCount; d++) {
      IAudioSessionEnumerator sessions;
      int sessionCount;
      try {
        IMMDevice device;
        devices.Item(d, out device);
        object manager;
        device.Activate(ref iid, CLSCTX_ALL, IntPtr.Zero, out manager);
        ((IAudioSessionManager2)manager).GetSessionEnumerator(out sessions);
        sessions.GetCount(out sessionCount);
      } catch (Exception e) {
        Console.Error.WriteLine("device " + d + ": " + e.Message);
        continue;
      }

      for (int s = 0; s < sessionCount; s++) {
        try {
          IAudioSessionControl2 session;
          sessions.GetSession(s, out session);
          int state;
          session.GetState(out state);
          uint pid;
          session.GetProcessId(out pid);
          if (state == AudioSessionStateActive && !pids.Contains(pid)) {
            pids.Add(pid);
          }
        } catch (Exception e) {
          Console.Error.WriteLine("device " + d + " session " + s + ": " + e.Message);
        }
      }
    }
    return pids;
  }
}
"@

foreach ($procId in [MicSessions]::ActivePids()) {
  $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
  if ($proc) { $proc.ProcessName } else { "pid:$procId" }
}
