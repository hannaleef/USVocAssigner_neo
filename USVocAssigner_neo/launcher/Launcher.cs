using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

// Lightweight launcher: avoid duplicating PyInstaller's entire _internal folder.
internal static class Launcher
{
    [STAThread]
    private static int Main()
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string[] candidates = {
            Path.Combine(root, @"dist\USVocAssigner\USVocAssigner.exe"),
            Path.Combine(root, @"USVocAssigner_neo\dist\USVocAssigner\USVocAssigner.exe")
        };
        foreach (string candidate in candidates)
        {
            if (!File.Exists(candidate)) continue;
            try
            {
                Process.Start(new ProcessStartInfo(candidate) {
                    WorkingDirectory = Path.GetDirectoryName(candidate),
                    UseShellExecute = true
                });
                return 0;
            }
            catch (Exception ex)
            {
                MessageBox.Show(ex.Message, "USVocAssigner", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
        }
        MessageBox.Show("Cannot find the application in dist\\USVocAssigner. Download or clone the complete repository; do not move the launcher alone.",
            "USVocAssigner", MessageBoxButtons.OK, MessageBoxIcon.Error);
        return 2;
    }
}
