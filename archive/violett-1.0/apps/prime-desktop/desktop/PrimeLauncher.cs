using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("VIOLETT Prime")]
[assembly: AssemblyDescription("Desktop window for the local VIOLETT Prime workspace")]
[assembly: AssemblyProduct("VIOLETT Prime")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class PrimeLauncher
{
    internal const string Address = "http://127.0.0.1:8766/";

    [STAThread]
    private static int Main()
    {
        try
        {
            string edge = LocateEdge();
            if (edge == null)
            {
                throw new InvalidOperationException("Microsoft Edge could not be found on this computer.");
            }

            string appFolder = Path.GetDirectoryName(Application.ExecutablePath);
            string profileFolder = Path.Combine(appFolder, "EdgeProfile");
            Directory.CreateDirectory(profileFolder);

            using (Process.Start(CreateStartInfo(edge, profileFolder)))
            {
                return 0;
            }
        }
        catch (Exception exception)
        {
            MessageBox.Show(exception.Message, "VIOLETT Prime", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    internal static ProcessStartInfo CreateStartInfo(string edge, string profileFolder)
    {
        return new ProcessStartInfo
        {
            FileName = edge,
            Arguments = "--app=" + Address + " --user-data-dir=\"" + profileFolder + "\" --no-first-run --no-default-browser-check",
            UseShellExecute = false
        };
    }

    internal static string LocateEdge()
    {
        const string appPath = @"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe";
        foreach (RegistryKey hive in new[] { Registry.CurrentUser, Registry.LocalMachine })
        {
            using (RegistryKey key = hive.OpenSubKey(appPath))
            {
                string candidate = key == null ? null : key.GetValue(null) as string;
                if (File.Exists(candidate))
                {
                    return candidate;
                }
            }
        }

        foreach (Environment.SpecialFolder root in new[]
        {
            Environment.SpecialFolder.ProgramFilesX86,
            Environment.SpecialFolder.ProgramFiles,
            Environment.SpecialFolder.LocalApplicationData
        })
        {
            string folder = Environment.GetFolderPath(root);
            if (String.IsNullOrEmpty(folder))
            {
                continue;
            }

            string candidate = Path.Combine(folder, @"Microsoft\Edge\Application\msedge.exe");
            if (File.Exists(candidate))
            {
                return candidate;
            }
        }

        return null;
    }
}
