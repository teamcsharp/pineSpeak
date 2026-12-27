using System;
using System.Diagnostics;
using System.IO;
using System.ServiceProcess;
using System.Threading;

namespace PineLinkHost
{
    public class PineLinkService : ServiceBase
    {
        private Process _child;
        private Thread _watchdog;
        private volatile bool _stopping;

        public PineLinkService()
        {
            ServiceName = "PineLink";
            CanStop = true;
            CanShutdown = true;
            AutoLog = true;
        }

        protected override void OnStart(string[] args)
        {
            _stopping = false;
            _watchdog = new Thread(RunLoop) { IsBackground = true };
            _watchdog.Start();
        }

        private void RunLoop()
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string script = Path.Combine(baseDir, "pinelink_service.py");
            string pyCfg = Path.Combine(baseDir, "python_path.txt");
            string pythonExe = File.Exists(pyCfg) ? File.ReadAllText(pyCfg).Trim() : "python.exe";
            if (string.IsNullOrEmpty(pythonExe)) pythonExe = "python.exe";

            while (!_stopping)
            {
                try
                {
                    var psi = new ProcessStartInfo
                    {
                        FileName = pythonExe,
                        Arguments = "\"" + script + "\"",
                        WorkingDirectory = baseDir,
                        UseShellExecute = false,
                        CreateNoWindow = true,
                        WindowStyle = ProcessWindowStyle.Hidden,
                    };
                    _child = Process.Start(psi);
                    if (_child != null)
                    {
                        _child.WaitForExit();
                    }
                }
                catch
                {
                }
                if (!_stopping)
                {
                    Thread.Sleep(3000);
                }
            }
        }

        protected override void OnStop()
        {
            _stopping = true;
            try
            {
                if (_child != null && !_child.HasExited)
                {
                    _child.Kill();
                    _child.WaitForExit(3000);
                }
            }
            catch
            {
            }
        }

        protected override void OnShutdown()
        {
            OnStop();
        }

        public static void Main()
        {
            ServiceBase.Run(new PineLinkService());
        }
    }
}
