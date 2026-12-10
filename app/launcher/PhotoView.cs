// 포토뷰 실행기: Windows 가 '앱'으로 인식하도록 하는 작은 exe.
// 같은 폴더의 image_viewer.py 를 pythonw 로 실행하고 받은 파일 경로를 넘긴다.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;

[assembly: AssemblyTitle("포토뷰")]
[assembly: AssemblyProduct("포토뷰")]
[assembly: AssemblyDescription("포토뷰")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

static class PhotoView
{
    [STAThread]
    static void Main(string[] args)
    {
        string dir = AppDomain.CurrentDomain.BaseDirectory;
        string script = Path.Combine(dir, "image_viewer.py");
        string py = null;
        string cfg = Path.Combine(dir, "python_path.txt");
        if (File.Exists(cfg))
        {
            string p = File.ReadAllText(cfg, Encoding.UTF8).Trim();
            if (File.Exists(p)) py = p;
        }
        if (py == null) py = "pythonw.exe";

        var sb = new StringBuilder();
        sb.Append('"').Append(script).Append('"');
        foreach (string a in args) sb.Append(" \"").Append(a).Append('"');

        var psi = new ProcessStartInfo(py, sb.ToString());
        psi.UseShellExecute = false;
        psi.WorkingDirectory = dir;
        try { Process.Start(psi); }
        catch (Exception e)
        {
            System.Windows.Forms.MessageBox.Show("포토뷰를 실행하지 못했습니다.\n" + e.Message, "포토뷰");
        }
    }
}
