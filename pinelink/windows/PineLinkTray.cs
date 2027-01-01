using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PineLinkTrayApp
{
    static class Program
    {
        private static Mutex _mutex;

        [STAThread]
        static void Main(string[] args)
        {
            if (args.Length > 0 && args[0] == "--send")
            {
                SendToPine.Paths(args);
                return;
            }
            if (args.Length > 0 && args[0] == "--send-clipboard")
            {
                SendToPine.Clip();
                return;
            }
            bool created;
            _mutex = new Mutex(true, "Local\\PineLinkTraySingleton", out created);
            if (!created)
            {
                return;
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new PineLinkTrayContext());
            try { _mutex.ReleaseMutex(); } catch { }
        }
    }

    internal static class NativeMethods
    {
        public const int WS_EX_TOPMOST = 0x00000008;
        public const int WS_EX_TOOLWINDOW = 0x00000080;
        public const int WS_EX_NOACTIVATE = 0x08000000;
        public const int SW_SHOWNOACTIVATE = 4;
        public const uint SWP_NOSIZE = 0x0001;
        public const uint SWP_NOMOVE = 0x0002;
        public const uint SWP_NOACTIVATE = 0x0010;
        public const uint SWP_SHOWWINDOW = 0x0040;
        public static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);
        public const int WM_NCLBUTTONDOWN = 0x00A1;
        public const int HTCAPTION = 0x0002;

        [DllImport("user32.dll")]
        public static extern IntPtr GetForegroundWindow();

        [DllImport("user32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        [DllImport("user32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);

        [DllImport("user32.dll")]
        public static extern bool ReleaseCapture();

        public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

        [DllImport("user32.dll")]
        public static extern bool EnumWindows(EnumWindowsProc callback, IntPtr lParam);

        [DllImport("user32.dll")]
        public static extern bool IsWindowVisible(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool IsIconic(IntPtr hWnd);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern int GetClassName(IntPtr hWnd, StringBuilder text, int count);

        [DllImport("user32.dll")]
        public static extern void keybd_event(byte key, byte scan, uint flags, UIntPtr extra);

        [DllImport("user32.dll")]
        public static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, string lParam);
    }

    // Remembers where the notebook window was, and puts a newly opened one back there.
    internal static class NotebookWindow
    {
        internal static string Title = "PineNote", Before = "PineSpeak Notebook";

        // While the pendant is being copied the title also says how far it is. A tab in an ordinary
        // browser window ends with the browser's name, and is not this window.
        internal static bool IsTitle(string text)
        {
            return text == Title || text == Before || (text.StartsWith(Title + ": ") || text.StartsWith(Before + ": ")) && !text.EndsWith("Edge") && !text.EndsWith("Google Chrome");
        }

        internal static string Store = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "PineLink", "notebook-window.txt");

        // The window has a browser profile of its own, signed out, so that Edge does not put its
        // writing and voice buttons over the pages. It starts once the page has left its settings
        // with PineLink, so that none are lost on the way.
        internal static string OwnProfile()
        {
            string folder = Path.GetDirectoryName(Store);
            if (!File.Exists(Path.Combine(folder, "notebook-settings.json"))) return "";
            return " --user-data-dir=\"" + Path.Combine(folder, "notebook-browser") + "\" --no-first-run --no-default-browser-check --disable-sync"
                + " --disable-features=msImplicitSignin,msEdgeComposeInlineStartWriting,msEdgeComposeInlineNewUX,msEdgeComposeInlineMiniMenu,msEdgeComposeInlineRewriteMouseSelectionEntry,"
                + "msEdgeComposeInlineRewriteKeyboardSelectionEntry,msEdgeComposeInlineRewriteContextMenuEntry,msEdgeComposeVoiceInput,msEdgeComposeNext,msEnableVoiceTypingContextMenu,msInlineComposeWebUI";
        }

        // PineSpeak's own program, which shows PineNote without a browser, and the desktop widget.
        internal static bool Own(string asked)
        {
            string folder = Path.Combine(Path.GetDirectoryName(Store), "window");
            string exe = Path.Combine(folder, "PineSpeak.exe");
            if (!File.Exists(exe) || !File.Exists(Path.Combine(folder, "ready.txt"))
                || !File.Exists(Path.Combine(folder, "resources", "app", "pinespeak-window.cjs"))) return false;
            try
            {
                var start = new ProcessStartInfo(exe, asked) { UseShellExecute = false, WorkingDirectory = folder };
                start.EnvironmentVariables.Remove("ELECTRON_RUN_AS_NODE");
                using (Process.Start(start)) { }
                return true;
            }
            catch { return false; }
        }

        [StructLayout(LayoutKind.Sequential)]
        internal struct Box { public int Left, Top, Right, Bottom; }

        [StructLayout(LayoutKind.Sequential)]
        private struct Placement { public int Length, Flags, ShowCmd, MinX, MinY, MaxX, MaxY; public Box Normal; }

        [StructLayout(LayoutKind.Sequential)]
        private struct MonitorInfo { public int Size; public Box Monitor, Work; public int Flags; }

        [DllImport("user32.dll")]
        internal static extern bool GetWindowRect(IntPtr window, out Box box);
        [DllImport("user32.dll")]
        private static extern bool GetWindowPlacement(IntPtr window, ref Placement placement);
        [DllImport("user32.dll")]
        internal static extern bool IsZoomed(IntPtr window);
        [DllImport("user32.dll")]
        private static extern IntPtr MonitorFromRect(ref Box box, uint flags);
        [DllImport("user32.dll")]
        private static extern IntPtr MonitorFromWindow(IntPtr window, uint flags);
        [DllImport("user32.dll")]
        private static extern bool GetMonitorInfo(IntPtr monitor, ref MonitorInfo info);
        [DllImport("user32.dll")]
        private static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);

        [DllImport("user32.dll")]
        private static extern int GetWindowLong(IntPtr window, int index);
        [DllImport("user32.dll")]
        private static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);

        // PineSpeak's own program keeps the window's place itself. Nothing here may move it or give it another size.
        internal static bool IsOwn(IntPtr window)
        {
            uint id;
            GetWindowThreadProcessId(window, out id);
            try { using (var p = Process.GetProcessById((int)id)) return p.ProcessName.Equals("PineSpeak", StringComparison.OrdinalIgnoreCase); }
            catch { return true; }  // gone or unknown: leave it alone
        }

        private static readonly object Gate = new object();
        private static IntPtr _known = IntPtr.Zero;
        private static string _saved;
        private static bool _started;

        internal static IntPtr Find()
        {
            IntPtr found = IntPtr.Zero;
            NativeMethods.EnumWindows((hWnd, l) =>
            {
                var text = new StringBuilder(256);
                if (!NativeMethods.IsWindowVisible(hWnd) || NativeMethods.GetWindowText(hWnd, text, 256) == 0
                    || !IsTitle(text.ToString())) return true;
                NativeMethods.GetClassName(hWnd, text, 64);
                if (!text.ToString().StartsWith("Chrome_WidgetWin")) return true;
                if ((GetWindowLong(hWnd, -16) & 0x00040000) == 0) return true;  // no frame to size it by: a list or note of the widget
                found = hWnd;
                return false;
            }, IntPtr.Zero);
            return found;
        }

        // Called twice a second, and by whoever just opened the window.
        internal static void Track()
        {
            lock (Gate)
            {
                RealPixels();
                IntPtr window = Find();
                bool first = !_started;
                _started = true;
                if (window == IntPtr.Zero) { _known = IntPtr.Zero; return; }
                if (IsOwn(window)) { _known = window; return; }
                if (window != _known)
                {
                    _known = window;
                    // One that was open before this program started stays where it is.
                    if (!first) Restore(window);
                }
                Save(window);
            }
        }

        // Screens with different scaling: work in real pixels, so nothing is rounded.
        private static void RealPixels()
        {
            try { SetThreadDpiAwarenessContext(new IntPtr(-4)); } catch (EntryPointNotFoundException) { }
        }

        private static void Save(IntPtr window)
        {
            if (NativeMethods.IsIconic(window)) return;
            Box box;
            bool zoomed = IsZoomed(window);
            if (!GetWindowRect(window, out box)) return;
            if (zoomed)
            {
                var placement = new Placement { Length = Marshal.SizeOf(typeof(Placement)) };
                if (!GetWindowPlacement(window, ref placement)) return;
                box = placement.Normal;
            }
            else
            {
                // Full screen (F11) is not a place.
                var info = new MonitorInfo { Size = Marshal.SizeOf(typeof(MonitorInfo)) };
                if (GetMonitorInfo(MonitorFromRect(ref box, 2), ref info) && info.Monitor.Equals(box)) return;
            }
            if (box.Right - box.Left < 100 || box.Bottom - box.Top < 100) return;
            string line = string.Join(" ", new[] { box.Left, box.Top, box.Right, box.Bottom, zoomed ? 1 : 0 });
            if (line == _saved) return;
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(Store));
                File.WriteAllText(Store, line);
                _saved = line;
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        private static void Restore(IntPtr window)
        {
            var n = new int[5];
            try
            {
                string[] parts = File.ReadAllText(Store).Split(' ');
                if (parts.Length != 5) return;
                for (int i = 0; i < 5; i++) if (!int.TryParse(parts[i], out n[i])) return;
            }
            catch (IOException) { return; }
            catch (UnauthorizedAccessException) { return; }
            var want = new Box { Left = n[0], Top = n[1], Right = n[2], Bottom = n[3] };
            // That screen is not connected now: leave the window where it can be seen.
            IntPtr screen = MonitorFromRect(ref want, 0);
            if (screen == IntPtr.Zero) return;
            // Edge normally puts it there by itself; this is for when it did not.
            // Edge may still be placing its new window, and a move to a screen with other
            // scaling resizes it, so look again until it stays put.
            for (int i = 0, right = 0; i < 12 && right < 3; i++)
            {
                Box now;
                if (!GetWindowRect(window, out now)) return;
                bool zoomed = IsZoomed(window);
                if (n[4] == 1 ? zoomed && MonitorFromWindow(window, 2) == screen : !zoomed && now.Equals(want)) right++;
                else
                {
                    right = 0;
                    if (zoomed) NativeMethods.ShowWindow(window, 9);
                    NativeMethods.SetWindowPos(window, IntPtr.Zero, want.Left, want.Top,
                        want.Right - want.Left, want.Bottom - want.Top, 0x0004 | 0x0010);
                    if (n[4] == 1) NativeMethods.ShowWindow(window, 3);
                }
                Thread.Sleep(60);
            }
        }
    }

    internal static class PineApi
    {
        public static readonly string BaseUrl =
            (Environment.GetEnvironmentVariable("PINELINK_URL") ?? "http://127.0.0.1:8189").TrimEnd('/');
        private static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };

        public static Dictionary<string, object> Get(string path, int timeoutMs = 2500)
        {
            return Request("GET", path, null, timeoutMs);
        }

        public static Dictionary<string, object> Post(string path, object body = null, int timeoutMs = 5000, bool includeFailure = false)
        {
            return Request("POST", path, body ?? new Dictionary<string, object>(), timeoutMs, includeFailure);
        }

        public static Dictionary<string, object> ParseJson(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return null;
            try { return Json.Deserialize<Dictionary<string, object>>(raw); }
            catch { return null; }
        }

        private static Dictionary<string, object> Request(string method, string path, object body, int timeoutMs, bool includeFailure = false)
        {
            try
            {
                var req = (HttpWebRequest)WebRequest.Create(BaseUrl + path);
                req.Method = method;
                req.Timeout = timeoutMs;
                req.ReadWriteTimeout = timeoutMs;
                req.Accept = "application/json";
                req.Proxy = null;
                if (body != null)
                {
                    byte[] bytes = Encoding.UTF8.GetBytes(Json.Serialize(body));
                    req.ContentType = "application/json";
                    req.ContentLength = bytes.Length;
                    using (var s = req.GetRequestStream()) s.Write(bytes, 0, bytes.Length);
                }
                using (var resp = (HttpWebResponse)req.GetResponse())
                using (var sr = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                {
                    string raw = sr.ReadToEnd();
                    return string.IsNullOrWhiteSpace(raw)
                        ? new Dictionary<string, object>()
                        : Json.Deserialize<Dictionary<string, object>>(raw);
                }
            }
            catch (WebException exc)
            {
                if (includeFailure && exc.Response != null)
                    try { using (var resp = exc.Response) using (var sr = new StreamReader(resp.GetResponseStream(), Encoding.UTF8)) return ParseJson(sr.ReadToEnd()); } catch { }
                return null;
            }
            catch
            {
                return null;
            }
        }

        public static string Str(Dictionary<string, object> d, string key, string fallback = "")
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null) return fallback;
            return Convert.ToString(d[key]) ?? fallback;
        }

        public static bool Bool(Dictionary<string, object> d, string key)
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null) return false;
            try { return Convert.ToBoolean(d[key]); } catch { return false; }
        }

        public static double Num(Dictionary<string, object> d, string key, double fallback = 0.0)
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null) return fallback;
            try { return Convert.ToDouble(d[key]); } catch { return fallback; }
        }

        public static List<object> Items(Dictionary<string, object> d, string key)
        {
            var result = new List<object>();
            if (d == null || !d.ContainsKey(key)) return result;
            // Deserialize<Dictionary<string, object>> yields ArrayList for nested
            // JSON arrays. Also accept arrays used by callers and test fixtures.
            var values = d[key] as System.Collections.IList;
            if (values != null) foreach (var value in values) result.Add(value);
            return result;
        }

        public static bool TryCopyHistoryText(Dictionary<string, object> item)
        {
            string text = Str(item, "text");
            if (!Bool(item, "transcript_ready") || string.IsNullOrWhiteSpace(text)) return false;
            try
            {
                // Run on the tray's STA UI thread. Use the complete cached text,
                // not its preview, and never overwrite it with a late API reply.
                var data = new DataObject();
                data.SetText(text, TextDataFormat.UnicodeText);
                Clipboard.SetDataObject(data, true, 10, 20);
                return true;
            }
            catch { return false; }
        }

        public static List<string> StrList(Dictionary<string, object> d, string key)
        {
            var outList = new List<string>();
            foreach (var o in Items(d, key))
            {
                string s = Convert.ToString(o);
                if (!string.IsNullOrWhiteSpace(s)) outList.Add(s.Trim());
            }
            return outList;
        }
    }

    // "Send to Pine" in the right-click menu of Explorer and the desktop.
    internal static class SendToPine
    {
        private const string Verb = "SendToPine";
        private static bool? _shown;

        public static void Paths(string[] args)
        {
            var paths = new List<string>();
            for (int i = 1; i < args.Length; i++) paths.Add(args[i].TrimEnd('"'));
            Send(new Dictionary<string, object> { { "paths", paths } });
        }

        public static void Clip()
        {
            try
            {
                if (Clipboard.ContainsFileDropList())
                {
                    var paths = new List<string>();
                    foreach (string p in Clipboard.GetFileDropList()) paths.Add(p);
                    Send(new Dictionary<string, object> { { "paths", paths } });
                }
                else if (Clipboard.ContainsText())
                {
                    Send(new Dictionary<string, object> { { "text", Clipboard.GetText() } });
                }
                else if (Clipboard.ContainsImage())
                {
                    string folder = Path.Combine(Path.GetTempPath(), "PineLink");
                    Directory.CreateDirectory(folder);
                    foreach (string old in Directory.GetFiles(folder, "Picture *.png"))
                        if (File.GetLastWriteTime(old) < DateTime.Now.AddDays(-1)) try { File.Delete(old); } catch { }
                    string file = Path.Combine(folder, "Picture " + DateTime.Now.ToString("yyyy-MM-dd HH.mm.ss") + ".png");
                    using (var image = Clipboard.GetImage()) image.Save(file, System.Drawing.Imaging.ImageFormat.Png);
                    Send(new Dictionary<string, object> { { "paths", new List<string> { file } } });
                }
                else Say("There is nothing on the clipboard that can be sent.");
            }
            catch (ExternalException) { Say("Another program is using the clipboard. Try again."); }
        }

        private static void Send(Dictionary<string, object> what)
        {
            if (PineApi.Post("/send", what, 15000) == null)
                Say("PineLink did not take it. It may be starting or updating: try again in a moment.");
        }

        private static void Say(string text)
        {
            MessageBox.Show(text, "Send to Pine", MessageBoxButtons.OK, MessageBoxIcon.Information);
        }

        // The entries are there only while PineLink is running.
        public static void Show(bool on, Icon icon)
        {
            if (_shown == on) return;
            try
            {
                string exe = Application.ExecutablePath;
                using (var classes = Microsoft.Win32.Registry.CurrentUser.CreateSubKey(@"Software\Classes"))
                {
                    if (on)
                    {
                        string ico = Path.Combine(Path.GetDirectoryName(exe), "pine.ico");
                        WriteIcon(icon, ico);
                        Add(classes, "*", "Send to Pine", "\"" + exe + "\" --send \"%1\"", ico);
                        Add(classes, "Directory", "Send to Pine", "\"" + exe + "\" --send \"%1\"", ico);
                        Add(classes, @"Directory\Background", "Send clipboard to Pine", "\"" + exe + "\" --send-clipboard", ico);
                    }
                    else Remove(classes);
                }
                _shown = on;
            }
            catch (Exception) { }
        }

        private static void Add(Microsoft.Win32.RegistryKey classes, string kind, string label, string command, string ico)
        {
            using (var key = classes.CreateSubKey(kind + @"\shell\" + Verb))
            {
                key.SetValue("MUIVerb", label);
                key.SetValue("Icon", ico);
                key.SetValue("MultiSelectModel", "Player");  // more than fifteen files at once
                using (var run = key.CreateSubKey("command")) run.SetValue("", command);
            }
        }

        private static void Remove(Microsoft.Win32.RegistryKey classes)
        {
            foreach (string kind in new[] { "*", "Directory", @"Directory\Background" })
                classes.DeleteSubKeyTree(kind + @"\shell\" + Verb, false);
        }

        // Icon.Save would keep only sixteen colours of an icon that was drawn.
        private static void WriteIcon(Icon icon, string path)
        {
            using (var bmp = icon.ToBitmap())
            using (var png = new MemoryStream())
            {
                bmp.Save(png, System.Drawing.Imaging.ImageFormat.Png);
                using (var o = new BinaryWriter(File.Create(path)))
                {
                    o.Write((short)0); o.Write((short)1); o.Write((short)1);
                    o.Write((byte)bmp.Width); o.Write((byte)bmp.Height); o.Write((short)0);
                    o.Write((short)1); o.Write((short)32); o.Write((int)png.Length); o.Write(22);
                    o.Write(png.ToArray());
                }
            }
        }
    }

    // How a sending goes, with room to say more about it. It never takes the keyboard by itself,
    // and closes by itself when nothing is typed.
    /// <summary>A reminder that is due. It stays in the corner, without taking the keyboard, until it is answered.</summary>
    internal class ReminderForm : Form
    {
        private static readonly Dictionary<string, ReminderForm> Open = new Dictionary<string, ReminderForm>();
        private readonly string _id;
        private readonly Label _note;

        internal static void Remind(Dictionary<string, object> due)
        {
            string id = PineApi.Str(due, "id");
            if (id.Length == 0 || Open.ContainsKey(id)) return;
            var form = new ReminderForm(id, PineApi.Str(due, "title"), PineApi.Str(due, "text"), PineApi.Str(due, "due"));
            Open[id] = form;
            form.FormClosed += (s, e) => { Open.Remove(id); Stack(); form.Dispose(); };
            form.Show();
            Stack();
            System.Media.SystemSounds.Exclamation.Play();
        }

        protected override bool ShowWithoutActivation { get { return true; } }
        protected override CreateParams CreateParams
        {
            get { var p = base.CreateParams; p.ExStyle |= 0x08000000 | 0x80 | 0x8; return p; }  // never active, no taskbar button, on top
        }

        private static void Stack()
        {
            var area = Screen.PrimaryScreen.WorkingArea;
            int bottom = area.Bottom - 14;
            foreach (var form in Open.Values)
            {
                form.Location = new Point(area.Right - form.Width - 14, Math.Max(area.Top, bottom - form.Height));
                bottom = form.Top - 10;
            }
        }

        private ReminderForm(string id, string title, string text, string due)
        {
            _id = id;
            Text = "Reminder";
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            StartPosition = FormStartPosition.Manual;
            BackColor = Color.FromArgb(22, 32, 26);
            ForeColor = Color.FromArgb(233, 241, 235);
            Font = new Font("Segoe UI", 9.5f);
            float k;
            using (var g = CreateGraphics()) k = g.DpiX / 96f;
            Func<int, int> px = n => (int)Math.Round(n * k);
            string said = title.Length > 0 && title != text ? title + "\r\n" + text : text;
            if (said.Length > 320) said = said.Substring(0, 317) + "...";
            var body = new Label { Text = said, Left = px(58), Top = px(34), MaximumSize = new Size(px(300), px(170)), AutoSize = true, UseMnemonic = false };
            var head = new Label { Text = "Reminder", Left = px(58), Top = px(12), AutoSize = true, ForeColor = Color.FromArgb(143, 220, 176), Font = new Font("Segoe UI Semibold", 9.5f) };
            Controls.Add(head);
            Controls.Add(body);
            int y = body.Top + body.GetPreferredSize(body.MaximumSize).Height + px(6);
            _note = new Label { Text = due, Left = px(58), Top = y, AutoSize = true, ForeColor = Color.FromArgb(147, 166, 154) };
            Controls.Add(_note);
            y += px(28);
            int x = px(14);
            Action<string, int, Action> add = (name, width, run) =>
            {
                var b = new Button { Text = name, Left = x, Top = y, Width = px(width), Height = px(30), FlatStyle = FlatStyle.Flat, TabStop = false, BackColor = Color.FromArgb(34, 48, 42) };
                b.FlatAppearance.BorderColor = Color.FromArgb(71, 97, 79);
                b.Click += (s, e) => run();
                Controls.Add(b);
                x += b.Width + px(6);
            };
            add("Done", 62, () => Answer("done", true));
            add("10 min", 66, () => Snooze(DateTime.Now.AddMinutes(10)));
            add("1 hour", 66, () => Snooze(DateTime.Now.AddHours(1)));
            add("Tomorrow", 82, () => Snooze(DateTime.Today.AddDays(1).AddHours(9)));
            add("Open", 62, () => { PineApi.Post("/notebook/api/local/goto", new Dictionary<string, object> { { "id", _id } }); PineLinkTrayContext.OpenNotebook(); });
            ClientSize = new Size(px(384), y + px(44));
            Paint += (s, e) =>
            {
                e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
                using (var edge = new Pen(Color.FromArgb(77, 150, 109))) e.Graphics.DrawRectangle(edge, 0, 0, Width - 1, Height - 1);
                using (var ring = new Pen(Color.FromArgb(143, 220, 176), 2.2f * k)) e.Graphics.DrawEllipse(ring, px(15), px(15), px(30), px(30));
                using (var mark = new SolidBrush(Color.FromArgb(143, 220, 176)))
                {
                    e.Graphics.FillRectangle(mark, px(29) - k * 0.2f, px(22), 2.6f * k, 10 * k);
                    e.Graphics.FillEllipse(mark, px(28) + 0.5f * k, px(35), 3.4f * k, 3.4f * k);
                }
            };
        }

        private void Snooze(DateTime at)
        {
            Answer("due", (at.ToUniversalTime() - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds);
        }

        private void Answer(string what, object value)
        {
            _note.Text = "Saving...";
            Enabled = false;
            ThreadPool.QueueUserWorkItem(_ =>
            {
                bool saved = PineApi.Post("/notebook/api/notebook/pages/" + Uri.EscapeDataString(_id), new Dictionary<string, object> { { what, value } }) != null;
                try
                {
                    BeginInvoke((Action)(() => { if (saved) Close(); else { Enabled = true; _note.Text = "Spark did not answer. Try again."; } }));
                }
                catch (InvalidOperationException) { }
            });
        }
    }

    internal class SendForm : Form
    {
        private static readonly List<SendForm> Open = new List<SendForm>();
        public readonly string Key;
        private string _id, _name;
        private bool _touched, _saveWhenDone;
        private readonly Label _state;
        private readonly Panel _bar, _track;
        private readonly TextBox _title, _tags, _note;
        private readonly CheckBox _idea;
        private readonly Button _save, _show;
        private readonly Action _openNotebook;
        private readonly System.Windows.Forms.Timer _close = new System.Windows.Forms.Timer { Interval = 7000 };

        public SendForm(string key, string label, Icon icon, Action openNotebook)
        {
            Key = key;
            _name = label;
            _openNotebook = openNotebook;
            Text = "Send to Pine";
            Icon = icon;
            AutoScaleDimensions = new SizeF(96f, 96f);
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(360, 262);
            FormBorderStyle = FormBorderStyle.FixedToolWindow;
            StartPosition = FormStartPosition.Manual;
            ShowInTaskbar = false;
            TopMost = true;
            BackColor = Color.FromArgb(13, 25, 20);
            ForeColor = Color.FromArgb(232, 244, 237);
            Font = new Font("Segoe UI", 9.2f);

            _state = new Label { Location = new Point(14, 10), Size = new Size(332, 20), AutoEllipsis = true, UseMnemonic = false, Text = "Sending " + label };
            _track = new Panel { Location = new Point(14, 33), Size = new Size(332, 4), BackColor = Color.FromArgb(32, 54, 44) };
            _bar = new Panel { Location = new Point(0, 0), Size = new Size(0, 4), BackColor = Color.FromArgb(143, 220, 176) };
            _track.Controls.Add(_bar);
            Controls.Add(_state);
            Controls.Add(_track);
            _title = Field("Title", 48, 24, false);
            _tags = Field("Tags", 80, 24, false);
            _note = Field("Note", 112, 92, true);
            _idea = new CheckBox { Text = "It is an idea", Location = new Point(64, 212), AutoSize = true };
            _idea.CheckedChanged += (s, e) => Touch();
            Controls.Add(_idea);
            _show = Button("Open", 186, () => { if (_id != null) { OpenEntry(); Close(); } });
            _show.Enabled = false;
            _save = Button("Close", 270, SaveOrClose);
            AcceptButton = null;
            _close.Tick += (s, e) => { if (!_touched && !Bounds.Contains(Cursor.Position)) Close(); };
            FormClosed += (s, e) => { _close.Dispose(); Open.Remove(this); };

            var area = Screen.FromPoint(Cursor.Position).WorkingArea;
            Load += (s, e) => Location = new Point(area.Right - Width - 14, Math.Max(area.Top, area.Bottom - (Height + 8) * (1 + Open.IndexOf(this)) - 6));
            Open.Add(this);
        }

        protected override bool ShowWithoutActivation { get { return true; } }

        private TextBox Field(string label, int y, int height, bool many)
        {
            Controls.Add(new Label { Text = label, Location = new Point(14, y + 3), AutoSize = true, ForeColor = Color.FromArgb(156, 204, 180) });
            var box = new TextBox { Location = new Point(64, y), Size = new Size(282, height), Multiline = many, AcceptsReturn = many, BorderStyle = BorderStyle.FixedSingle,
                BackColor = Color.FromArgb(10, 20, 15), ForeColor = Color.FromArgb(235, 247, 240), AccessibleName = label };
            box.TextChanged += (s, e) => Touch();
            Controls.Add(box);
            return box;
        }

        private Button Button(string text, int x, Action run)
        {
            var b = new Button { Text = text, Location = new Point(x, 224), Size = new Size(76, 28), FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(24, 78, 56), ForeColor = Color.FromArgb(232, 255, 242) };
            b.FlatAppearance.BorderColor = Color.FromArgb(72, 178, 128);
            b.Click += (s, e) => run();
            Controls.Add(b);
            return b;
        }

        private void Touch()
        {
            _touched = true;
            _save.Text = "Save";
        }

        public void Progress(double part)
        {
            _bar.Width = (int)(_track.Width * Math.Max(0, Math.Min(1, part)));
        }

        public void Done(string id, string title, int missed)
        {
            _id = id;
            Progress(1);
            _state.Text = missed > 0 ? "In PineShare, but " + missed + (missed == 1 ? " file" : " files") + " could not be read" : "In PineShare: " + title;
            _show.Enabled = true;
            if (_saveWhenDone) Save();
            else if (missed == 0) _close.Start();
        }

        public void Failed(string error)
        {
            _bar.BackColor = Color.FromArgb(214, 110, 84);
            Progress(1);
            _state.Text = "Not sent: " + error;
            new ToolTip().SetToolTip(_state, error);
            _saveWhenDone = false;
            _save.Enabled = true;
            _save.Text = "Close";
            _touched = true;
            _id = null;
            _failed = true;
        }
        private bool _failed;

        private void SaveOrClose()
        {
            if (!_touched || _failed) { Close(); return; }
            _save.Enabled = false;
            if (_id == null) { _saveWhenDone = true; _state.Text = "Saving once " + _name + " has arrived"; return; }
            Save();
        }

        private void Save()
        {
            var body = new Dictionary<string, object> { { "id", _id }, { "title", _title.Text }, { "tags", _tags.Text }, { "note", _note.Text }, { "idea", _idea.Checked } };
            ThreadPool.QueueUserWorkItem(_ =>
            {
                bool ok = PineApi.Post("/send/details", body, 40000) != null;
                try
                {
                    BeginInvoke((Action)(() =>
                    {
                        if (ok) { Close(); return; }
                        _saveWhenDone = false;
                        _save.Enabled = true;
                        _state.Text = "It was sent, but these details were not saved. Try again.";
                    }));
                }
                catch (InvalidOperationException) { }
            });
        }

        private void OpenEntry()
        {
            // The notebook asks for this when it comes to the front, or opens.
            string id = _id;
            ThreadPool.QueueUserWorkItem(_ =>
            {
                PineApi.Post("/notebook/api/local/goto", new Dictionary<string, object> { { "id", id } });
                _openNotebook();
            });
        }
    }

    internal static class PineTreeIconFactory
    {
        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool DestroyIcon(IntPtr hIcon);

        public static Icon Create(Color foliageLight, Color foliageDark, Color trunkColor, Color? dotColor)
        {
            using (var bmp = new Bitmap(32, 32, System.Drawing.Imaging.PixelFormat.Format32bppArgb))
            using (var g = Graphics.FromImage(bmp))
            {
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                g.Clear(Color.Transparent);

                using (var outlinePen = new Pen(Color.FromArgb(190, 9, 20, 15), 2.4f) { LineJoin = LineJoin.Round })
                using (var trunkBrush = new SolidBrush(trunkColor))
                using (var darkBrush = new SolidBrush(foliageDark))
                using (var lightBrush = new SolidBrush(foliageLight))
                {
                    var trunk = new RectangleF(13.2f, 23.0f, 5.6f, 7.2f);
                    g.FillRectangle(new SolidBrush(Color.FromArgb(180, 10, 18, 14)), trunk.X - 0.8f, trunk.Y - 0.5f, trunk.Width + 1.6f, trunk.Height + 1.2f);
                    g.FillRectangle(trunkBrush, trunk);

                    PointF[] bottomTier = { new PointF(16f, 11.5f), new PointF(28.2f, 24.8f), new PointF(3.8f, 24.8f) };
                    PointF[] midTier = { new PointF(16f, 6.2f), new PointF(25.8f, 18.2f), new PointF(6.2f, 18.2f) };
                    PointF[] topTier = { new PointF(16f, 1.5f), new PointF(22.8f, 11.8f), new PointF(9.2f, 11.8f) };

                    g.DrawPolygon(outlinePen, bottomTier);
                    g.FillPolygon(darkBrush, bottomTier);
                    g.DrawPolygon(outlinePen, midTier);
                    g.FillPolygon(darkBrush, midTier);
                    g.DrawPolygon(outlinePen, topTier);
                    g.FillPolygon(lightBrush, topTier);

                    PointF[] midHighlight = { new PointF(16f, 6.5f), new PointF(16f, 17.8f), new PointF(6.8f, 17.8f) };
                    PointF[] botHighlight = { new PointF(16f, 11.8f), new PointF(16f, 24.4f), new PointF(4.4f, 24.4f) };
                    using (var hiBrush = new SolidBrush(Color.FromArgb(85, foliageLight)))
                    {
                        g.FillPolygon(hiBrush, botHighlight);
                        g.FillPolygon(hiBrush, midHighlight);
                    }

                    if (dotColor.HasValue)
                    {
                        using (var dotBorder = new SolidBrush(Color.FromArgb(230, 10, 20, 16)))
                        using (var dotFill = new SolidBrush(dotColor.Value))
                        {
                            g.FillEllipse(dotBorder, 20.5f, 20.5f, 10.5f, 10.5f);
                            g.FillEllipse(dotFill, 22.0f, 22.0f, 7.5f, 7.5f);
                        }
                    }
                }

                IntPtr hIcon = bmp.GetHicon();
                try { return (Icon)Icon.FromHandle(hIcon).Clone(); }
                finally { DestroyIcon(hIcon); }
            }
        }
    }

    internal class DarkMenuRenderer : ToolStripProfessionalRenderer
    {
        public DarkMenuRenderer() : base(new DarkColorTable()) { }

        protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e)
        {
            e.TextColor = e.Item.Enabled ? Color.FromArgb(232, 245, 238) : Color.FromArgb(142, 179, 160);
            base.OnRenderItemText(e);
        }

        protected override void OnRenderArrow(ToolStripArrowRenderEventArgs e)
        {
            e.ArrowColor = Color.FromArgb(145, 232, 190);
            base.OnRenderArrow(e);
        }

        private class DarkColorTable : ProfessionalColorTable
        {
            private static readonly Color Bg = Color.FromArgb(14, 26, 21);
            private static readonly Color Border = Color.FromArgb(52, 92, 74);
            private static readonly Color Hover = Color.FromArgb(32, 66, 50);

            public override Color ToolStripDropDownBackground { get { return Bg; } }
            public override Color ImageMarginGradientBegin { get { return Bg; } }
            public override Color ImageMarginGradientMiddle { get { return Bg; } }
            public override Color ImageMarginGradientEnd { get { return Bg; } }
            public override Color MenuBorder { get { return Border; } }
            public override Color MenuItemBorder { get { return Color.FromArgb(78, 145, 113); } }
            public override Color MenuItemSelected { get { return Hover; } }
            public override Color MenuItemSelectedGradientBegin { get { return Hover; } }
            public override Color MenuItemSelectedGradientEnd { get { return Hover; } }
            public override Color SeparatorDark { get { return Color.FromArgb(38, 65, 53); } }
            public override Color SeparatorLight { get { return Bg; } }
        }
    }

    internal class SmoothFlowPanel : FlowLayoutPanel
    {
        public SmoothFlowPanel()
        {
            DoubleBuffered = true;
            SetStyle(ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint, true);
        }
    }

    /// <summary>
    /// 0 ms native Win32 non-activating Clipboard History macro-pad overlay.
    /// Lives completely outside PineBox Desktop's Electron event loop so it snaps
    /// open at the cursor monitor in &lt;5 ms without stealing text-box focus.
    /// </summary>
    internal class PineLinkHistoryForm : Form
    {
        private readonly TextBox _searchBox;
        private readonly Button _tagBtn;
        private readonly Button _syncBtn;
        private readonly Button _wifiBtn;
        private readonly Button _rtcBtn;
        private readonly Button _closeBtn;
        private readonly Label _statusLabel;
        private readonly FlowLayoutPanel _tagBar;
        private readonly SmoothFlowPanel _listPanel;
        private readonly System.Windows.Forms.Timer _debounce;

        private readonly Action<string> _onNotify;
        private readonly Action _onToggleRtc;
        private readonly Action _onAutoLinkWifi;

        private List<Dictionary<string, object>> _cachedItems = new List<Dictionary<string, object>>();
        private List<string> _savedTags = new List<string>();
        private string _activeTag = "";
        private int _totalCount;
        private bool _cacheLoaded;
        private int _refreshGeneration;
        private bool _rtcActive;
        private bool _wifiUp;
        private string _wifiSsid = "";
        private IntPtr _lastExternalHwnd = IntPtr.Zero;
        private bool _tookFocusForSearch;
        private DateTime _lastShownAt = DateTime.MinValue;

        public PineLinkHistoryForm(Icon icon, Action<string> onNotify, Action onToggleRtc, Action onAutoLinkWifi)
        {
            _onNotify = onNotify;
            _onToggleRtc = onToggleRtc;
            _onAutoLinkWifi = onAutoLinkWifi;

            Text = "PineLink Clipboard History";
            Icon = icon;
            Size = new Size(466, 560);
            MinimumSize = new Size(380, 380);
            StartPosition = FormStartPosition.Manual;
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            TopMost = true;
            DoubleBuffered = true;
            BackColor = Color.FromArgb(11, 22, 17);
            ForeColor = Color.FromArgb(232, 244, 237);
            Font = new Font("Segoe UI", 9.2f);
            Padding = new Padding(1);
            KeyPreview = true;
            KeyDown += (s, e) =>
            {
                if (e.KeyCode == Keys.Escape)
                {
                    e.Handled = true;
                    DismissOverlay();
                }
            };

            // Outer crisp emerald border
            Paint += (s, e) =>
            {
                using (var pen = new Pen(Color.FromArgb(62, 122, 92), 1.5f))
                {
                    e.Graphics.DrawRectangle(pen, 0, 0, Width - 1, Height - 1);
                }
            };

            // Header bar (draggable)
            var header = new Panel
            {
                Dock = DockStyle.Top,
                Height = 46,
                Padding = new Padding(12, 9, 10, 7),
                BackColor = Color.FromArgb(15, 31, 24)
            };
            header.MouseDown += DragWindowMouseDown;

            var lblHeader = new Label
            {
                Text = "Clipboard history",
                Dock = DockStyle.Left,
                Width = 128,
                TextAlign = ContentAlignment.MiddleLeft,
                Font = new Font("Segoe UI", 10.5f, FontStyle.Bold),
                ForeColor = Color.FromArgb(238, 250, 243),
                Cursor = Cursors.Hand
            };
            lblHeader.Click += (s, e) => { PineLinkTrayContext.OpenNotebook(); Hide(); };

            _searchBox = new TextBox
            {
                Dock = DockStyle.Fill,
                BackColor = Color.FromArgb(10, 20, 15),
                ForeColor = Color.FromArgb(235, 247, 240),
                BorderStyle = BorderStyle.FixedSingle,
                Font = new Font("Segoe UI", 9.5f)
            };
            SetCueBanner(_searchBox, "Filter entries...");
            _searchBox.MouseDown += (s, e) =>
            {
                CaptureExternalForeground();
                _tookFocusForSearch = true;
                NativeMethods.SetForegroundWindow(Handle);
                _searchBox.Focus();
            };

            _tagBtn = MakeBtn("+ Tag", 52, Color.FromArgb(22, 48, 36));
            _tagBtn.Dock = DockStyle.Right;
            _tagBtn.Click += (s, e) => AddSearchAsTag();

            _syncBtn = MakeBtn("\u21BB", 30, Color.FromArgb(22, 48, 36));
            _syncBtn.Dock = DockStyle.Right;
            _syncBtn.Font = new Font("Segoe UI", 10.5f, FontStyle.Bold);
            _syncBtn.Click += (s, e) => TriggerSync();

            _closeBtn = MakeBtn("\u2715", 30, Color.FromArgb(56, 28, 30));
            _closeBtn.Dock = DockStyle.Right;
            _closeBtn.ForeColor = Color.FromArgb(255, 198, 198);
            _closeBtn.FlatAppearance.BorderColor = Color.FromArgb(124, 58, 62);
            _closeBtn.FlatAppearance.MouseOverBackColor = Color.FromArgb(92, 38, 42);
            _closeBtn.Click += (s, e) => DismissOverlay();

            header.Controls.Add(_searchBox);
            header.Controls.Add(MakeSpacer(6));
            header.Controls.Add(_tagBtn);
            header.Controls.Add(MakeSpacer(5));
            header.Controls.Add(_syncBtn);
            header.Controls.Add(MakeSpacer(5));
            header.Controls.Add(_closeBtn);
            header.Controls.Add(lblHeader);

            // Sub-status bar with live transport badge + quick 0ms RTC toggle
            var statusBar = new Panel
            {
                Dock = DockStyle.Top,
                Height = 28,
                Padding = new Padding(12, 3, 10, 3),
                BackColor = Color.FromArgb(13, 27, 21)
            };
            statusBar.MouseDown += DragWindowMouseDown;

            _statusLabel = new Label
            {
                Dock = DockStyle.Fill,
                TextAlign = ContentAlignment.MiddleLeft,
                ForeColor = Color.FromArgb(154, 204, 178),
                Font = new Font("Segoe UI", 8.3f),
                Text = "Click a card to copy · Esc or \u2715 to close"
            };
            _statusLabel.MouseDown += DragWindowMouseDown;

            _wifiBtn = MakeBtn("Link 5G", 68, Color.FromArgb(18, 46, 58));
            _wifiBtn.Dock = DockStyle.Right;
            _wifiBtn.Font = new Font("Segoe UI", 7.8f, FontStyle.Bold);
            _wifiBtn.Click += (s, e) =>
            {
                if (_onAutoLinkWifi != null) _onAutoLinkWifi();
            };

            _rtcBtn = MakeBtn("Live Stream", 82, Color.FromArgb(20, 44, 33));
            _rtcBtn.Dock = DockStyle.Right;
            _rtcBtn.Font = new Font("Segoe UI", 7.8f, FontStyle.Bold);
            _rtcBtn.Click += (s, e) =>
            {
                if (_onToggleRtc != null) _onToggleRtc();
            };

            statusBar.Controls.Add(_statusLabel);
            statusBar.Controls.Add(_wifiBtn);
            statusBar.Controls.Add(MakeSpacer(4));
            statusBar.Controls.Add(_rtcBtn);

            // Tag pill bar (auto-hides when no tags saved)
            _tagBar = new FlowLayoutPanel
            {
                Dock = DockStyle.Top,
                AutoSize = true,
                MaximumSize = new Size(464, 56),
                Padding = new Padding(10, 4, 10, 4),
                BackColor = Color.FromArgb(12, 24, 19),
                Visible = false
            };

            // Scrollable entry list
            _listPanel = new SmoothFlowPanel
            {
                Dock = DockStyle.Fill,
                AutoScroll = true,
                FlowDirection = FlowDirection.TopDown,
                WrapContents = false,
                Padding = new Padding(9, 7, 9, 9),
                BackColor = Color.FromArgb(10, 20, 15)
            };
            _listPanel.SizeChanged += (s, e) => ResizeCards();

            Controls.Add(_listPanel);
            Controls.Add(_tagBar);
            Controls.Add(statusBar);
            Controls.Add(header);

            _debounce = new System.Windows.Forms.Timer { Interval = 180 };
            _debounce.Tick += (s, e) => { _debounce.Stop(); RefreshFromApiAsync(false); };
            _searchBox.TextChanged += (s, e) => { _debounce.Stop(); _debounce.Start(); };

            FormClosing += (s, e) =>
            {
                if (e.CloseReason == CloseReason.UserClosing)
                {
                    e.Cancel = true;
                    DismissOverlay();
                }
            };
        }

        protected override bool ShowWithoutActivation
        {
            get { return true; }
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams cp = base.CreateParams;
                cp.ExStyle |= NativeMethods.WS_EX_TOPMOST | NativeMethods.WS_EX_TOOLWINDOW | NativeMethods.WS_EX_NOACTIVATE;
                return cp;
            }
        }

        private void DragWindowMouseDown(object sender, MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Left)
            {
                NativeMethods.ReleaseCapture();
                NativeMethods.SendMessage(Handle, NativeMethods.WM_NCLBUTTONDOWN, new IntPtr(NativeMethods.HTCAPTION), IntPtr.Zero);
            }
        }

        private static Panel MakeSpacer(int width)
        {
            return new Panel { Dock = DockStyle.Right, Width = width, BackColor = Color.Transparent };
        }

        private static void SetCueBanner(TextBox tb, string text)
        {
            tb.HandleCreated += (s, e) =>
            {
                try { NativeMethods.SendMessage(tb.Handle, 0x1501, (IntPtr)1, text); } catch { }
            };
        }

        private static Button MakeBtn(string text, int width, Color bg)
        {
            var b = new Button
            {
                Text = text,
                Width = width,
                FlatStyle = FlatStyle.Flat,
                BackColor = bg,
                ForeColor = Color.FromArgb(214, 245, 228),
                Cursor = Cursors.Hand,
                Font = new Font("Segoe UI", 8.4f, FontStyle.Bold),
                TabStop = false
            };
            b.FlatAppearance.BorderColor = Color.FromArgb(56, 102, 80);
            b.FlatAppearance.MouseOverBackColor = Color.FromArgb(36, 76, 56);
            return b;
        }

        private void CaptureExternalForeground()
        {
            IntPtr fg = NativeMethods.GetForegroundWindow();
            if (fg != IntPtr.Zero && fg != Handle)
            {
                _lastExternalHwnd = fg;
            }
        }

        public void PrewarmHandle()
        {
            if (!IsHandleCreated) CreateHandle();
            RefreshFromApiAsync(true);
        }

        public void UpdateTransportState(bool rtcActive, bool wifiUp, string wifiSsid)
        {
            _rtcActive = rtcActive;
            _wifiUp = wifiUp;
            _wifiSsid = wifiSsid ?? "";
            if (IsDisposed) return;
            _rtcBtn.Text = rtcActive ? "\u26A1 RTC ON" : "Live Stream";
            _rtcBtn.BackColor = rtcActive ? Color.FromArgb(28, 88, 54) : Color.FromArgb(20, 44, 33);
            _rtcBtn.ForeColor = rtcActive ? Color.FromArgb(148, 255, 192) : Color.FromArgb(196, 232, 212);
            _wifiBtn.Text = wifiUp ? "WiFi OFF" : (string.IsNullOrEmpty(_wifiSsid) ? "Link 5G" : "5G Ready");
            _wifiBtn.BackColor = wifiUp ? Color.FromArgb(92, 52, 24) : (string.IsNullOrEmpty(_wifiSsid) ? Color.FromArgb(18, 46, 58) : Color.FromArgb(20, 56, 42));
            _wifiBtn.ForeColor = wifiUp ? Color.FromArgb(255, 214, 152) : Color.FromArgb(164, 234, 206);
            UpdateStatusLine();
        }

        private void UpdateStatusLine()
        {
            string linkTag = _rtcActive ? "\u26A1 RTC 0ms" : (_wifiUp ? "\u26A1 5G Wi-Fi" : "BLE Fast-Sync");
            string filterNote = string.IsNullOrEmpty(_activeTag) ? "" : (" · #" + _activeTag);
            _statusLabel.Text = string.Format("{0} · {1} of {2}{3}", linkTag, _cachedItems.Count, _totalCount, filterNote);
        }

        public void ToggleAtCursor()
        {
            // Ignore accidental toggle bounce within 350ms
            if (Visible)
            {
                if ((DateTime.UtcNow - _lastShownAt).TotalMilliseconds < 350) return;
                DismissOverlay();
                return;
            }
            ShowAtCursor();
        }

        public void ShowAtCursor()
        {
            CaptureExternalForeground();
            _tookFocusForSearch = false;
            _lastShownAt = DateTime.UtcNow;

            Point cursor = Cursor.Position;
            Rectangle wa = Screen.FromPoint(cursor).WorkingArea;
            int x = cursor.X + 18;
            int y = cursor.Y - 40;
            if (x + Width > wa.Right - 8) x = cursor.X - Width - 18;
            if (x < wa.Left + 8) x = wa.Left + 8;
            if (y + Height > wa.Bottom - 8) y = wa.Bottom - Height - 8;
            if (y < wa.Top + 8) y = wa.Top + 8;

            Location = new Point(x, y);
            ShowNoActivate();
            // Refresh silently in background so cached items show at 0ms!
            RefreshFromApiAsync(false);
        }

        public void ShowNearClock()
        {
            CaptureExternalForeground();
            _tookFocusForSearch = false;
            _lastShownAt = DateTime.UtcNow;

            Rectangle wa = Screen.PrimaryScreen.WorkingArea;
            Location = new Point(Math.Max(wa.Left + 8, wa.Right - Width - 12), Math.Max(wa.Top + 8, wa.Bottom - Height - 12));
            ShowNoActivate();
            RefreshFromApiAsync(false);
        }

        private void ShowNoActivate()
        {
            if (!IsHandleCreated) CreateHandle();
            NativeMethods.ShowWindow(Handle, NativeMethods.SW_SHOWNOACTIVATE);
            NativeMethods.SetWindowPos(
                Handle,
                NativeMethods.HWND_TOPMOST,
                Left,
                Top,
                Width,
                Height,
                NativeMethods.SWP_NOACTIVATE | NativeMethods.SWP_SHOWWINDOW);
            Visible = true;
        }

        public void DismissOverlay()
        {
            _tookFocusForSearch = false;
            if (Visible) Hide();
        }

        private void TriggerSync()
        {
            _statusLabel.Text = "Syncing & transcribing latest Clip recordings...";
            ThreadPool.QueueUserWorkItem(_ =>
            {
                PineApi.Post("/sync", null, 5000);
                Thread.Sleep(900);
                if (!IsDisposed) BeginInvoke((Action)(() => RefreshFromApiAsync(false)));
            });
        }

        private void AddSearchAsTag()
        {
            string val = (_searchBox.Text ?? "").Trim();
            if (string.IsNullOrEmpty(val)) return;
            if (!_savedTags.Exists(t => string.Equals(t, val, StringComparison.OrdinalIgnoreCase)))
            {
                _savedTags.Add(val);
                var copy = new List<string>(_savedTags);
                RenderTagBar();
                ThreadPool.QueueUserWorkItem(_ =>
                {
                    PineApi.Post("/tags", new Dictionary<string, object> { { "tags", copy.ToArray() } }, 4000);
                });
            }
            _activeTag = val;
            _searchBox.Text = val;
            RenderTagBar();
            RefreshFromApiAsync(false);
        }

        private void RemoveSavedTag(string tag)
        {
            _savedTags.RemoveAll(t => string.Equals(t, tag, StringComparison.OrdinalIgnoreCase));
            if (string.Equals(_activeTag, tag, StringComparison.OrdinalIgnoreCase))
            {
                _activeTag = "";
                _searchBox.Text = "";
            }
            var copy = new List<string>(_savedTags);
            RenderTagBar();
            ThreadPool.QueueUserWorkItem(_ =>
            {
                PineApi.Post("/tags", new Dictionary<string, object> { { "tags", copy.ToArray() } }, 4000);
            });
            RefreshFromApiAsync(false);
        }

        private void RenderTagBar()
        {
            _tagBar.SuspendLayout();
            _tagBar.Controls.Clear();
            if (_savedTags.Count == 0)
            {
                _tagBar.Visible = false;
                _tagBar.ResumeLayout();
                return;
            }
            foreach (string tag in _savedTags)
            {
                string captured = tag;
                bool selected = string.Equals(_activeTag, captured, StringComparison.OrdinalIgnoreCase);
                var pill = new FlowLayoutPanel
                {
                    AutoSize = true,
                    WrapContents = false,
                    BackColor = selected ? Color.FromArgb(36, 92, 64) : Color.FromArgb(20, 42, 32),
                    Padding = new Padding(5, 2, 3, 2),
                    Margin = new Padding(0, 0, 5, 3),
                    Cursor = Cursors.Hand
                };
                var lbl = new Label
                {
                    Text = "#" + captured,
                    AutoSize = true,
                    ForeColor = selected ? Color.FromArgb(236, 255, 244) : Color.FromArgb(172, 224, 198),
                    Font = new Font("Segoe UI", 8.0f, selected ? FontStyle.Bold : FontStyle.Regular),
                    Padding = new Padding(0, 1, 2, 0),
                    Cursor = Cursors.Hand
                };
                lbl.Click += (s, e) =>
                {
                    if (string.Equals(_activeTag, captured, StringComparison.OrdinalIgnoreCase))
                    {
                        _activeTag = "";
                        _searchBox.Text = "";
                    }
                    else
                    {
                        _activeTag = captured;
                        _searchBox.Text = captured;
                    }
                    RenderTagBar();
                    RefreshFromApiAsync(false);
                };
                var xBtn = new Label
                {
                    Text = "\u00D7",
                    AutoSize = true,
                    ForeColor = Color.FromArgb(176, 198, 186),
                    Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                    Padding = new Padding(2, 0, 2, 0),
                    Cursor = Cursors.Hand
                };
                xBtn.Click += (s, e) => RemoveSavedTag(captured);
                pill.Controls.Add(lbl);
                pill.Controls.Add(xBtn);
                _tagBar.Controls.Add(pill);
            }
            _tagBar.Visible = true;
            _tagBar.ResumeLayout();
        }

        public void RefreshFromApiAsync(bool silent)
        {
            string q = (_searchBox.Text ?? "").Trim();
            int generation = ++_refreshGeneration;
            if (!silent && !_cacheLoaded)
            {
                _statusLabel.Text = "Loading latest transcripts...";
            }
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var res = PineApi.Get("/history?limit=30&offset=0&q=" + Uri.EscapeDataString(q), 5000);
                var tagsRes = PineApi.Get("/tags", 3000);
                var list = new List<Dictionary<string, object>>();
                int total = 0;
                if (res != null && res.ContainsKey("items"))
                {
                    if (res.ContainsKey("total") && res["total"] != null)
                        try { total = Convert.ToInt32(res["total"]); } catch { }
                    foreach (var obj in PineApi.Items(res, "items"))
                    {
                        var d = obj as Dictionary<string, object>;
                        if (d != null) list.Add(d);
                    }
                }
                var tags = PineApi.StrList(tagsRes, "tags");
                if (!IsDisposed)
                {
                    try
                    {
                        BeginInvoke((Action)(() =>
                        {
                            if (generation != _refreshGeneration || q != (_searchBox.Text ?? "").Trim()) return;
                            if (tagsRes != null)
                            {
                                _savedTags = tags;
                                RenderTagBar();
                            }
                            RenderItems(list, total, res != null);
                        }));
                    }
                    catch { }
                }
            });
        }

        private void ResizeCards()
        {
            int w = Math.Max(300, _listPanel.ClientSize.Width - 22);
            foreach (Control c in _listPanel.Controls) c.Width = w;
        }

        private static string CollapseLines(string s)
        {
            if (string.IsNullOrEmpty(s)) return "";
            var sb = new StringBuilder(s.Length);
            bool lastSpace = false;
            for (int i = 0; i < s.Length; i++)
            {
                char ch = s[i];
                if (ch == '\r' || ch == '\n' || ch == '\t' || ch == ' ')
                {
                    if (!lastSpace)
                    {
                        sb.Append(' ');
                        lastSpace = true;
                    }
                }
                else
                {
                    sb.Append(ch);
                    lastSpace = false;
                }
            }
            return sb.ToString().Trim();
        }

        private static string FormatSavedTime(Dictionary<string, object> item)
        {
            string raw = PineApi.Str(item, "saved_at");
            if (string.IsNullOrEmpty(raw)) return "";
            double unix;
            if (double.TryParse(raw, System.Globalization.NumberStyles.Any, System.Globalization.CultureInfo.InvariantCulture, out unix) && unix > 1000000000)
            {
                var dt = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddSeconds(unix).ToLocalTime();
                return dt.ToString("MMM d, h:mm tt");
            }
            DateTime parsed;
            if (DateTime.TryParse(raw, out parsed))
            {
                return parsed.ToLocalTime().ToString("MMM d, h:mm tt");
            }
            return "";
        }

        private void RenderItems(List<Dictionary<string, object>> list, int total, bool ok)
        {
            if (!ok && _cacheLoaded)
            {
                _statusLabel.Text = "Offline - showing saved captures; Sync to retry.";
                return;
            }
            _cachedItems = list;
            _totalCount = total;
            _cacheLoaded = ok;

            _listPanel.SuspendLayout();
            while (_listPanel.Controls.Count > 0) _listPanel.Controls[0].Dispose();
            if (!ok)
            {
                _statusLabel.Text = "PineLink service unreachable — start PineLink from tray menu.";
                _listPanel.ResumeLayout();
                return;
            }
            UpdateStatusLine();

            if (list.Count == 0)
            {
                _listPanel.Controls.Add(new Label
                {
                    Name = "historyEmpty",
                    Text = string.IsNullOrWhiteSpace(_searchBox.Text)
                        ? "No saved captures yet. Record a clip or use Live Link to start."
                        : "No captures match this filter. Clear the search to see recent captures.",
                    AutoSize = false,
                    Width = Math.Max(300, _listPanel.ClientSize.Width - 22),
                    Height = 58,
                    Padding = new Padding(9),
                    ForeColor = Color.FromArgb(154, 204, 178)
                });
            }

            int cardWidth = Math.Max(300, _listPanel.ClientSize.Width - 22);
            foreach (var item in list)
            {
                string id = PineApi.Str(item, "id");
                string title = PineApi.Str(item, "title", "Saved transcript");
                string text = CollapseLines(PineApi.Str(item, "text"));
                string source = PineApi.Str(item, "source", "clip");
                bool ready = PineApi.Bool(item, "transcript_ready") && !string.IsNullOrEmpty(text);
                bool audioAvail = PineApi.Bool(item, "audio_available");
                string when = FormatSavedTime(item);
                string sourceLabel = source == "nabu" ? "Nabu dictation" : (source == "live_link" ? "Live Link" : (source == "quick_clipboard" ? "Quick capture" : "Clip recording"));
                string metaRight = string.IsNullOrEmpty(when) ? sourceLabel : (sourceLabel + " \u00B7 " + when);

                var card = new Panel
                {
                    Name = "historyCard",
                    Tag = id,
                    Width = cardWidth,
                    BackColor = Color.FromArgb(18, 36, 28),
                    Margin = new Padding(0, 0, 0, 7),
                    Cursor = ready ? Cursors.Hand : Cursors.Default
                };
                Color cardBgNormal = Color.FromArgb(18, 36, 28);
                Color cardBgHover = Color.FromArgb(24, 50, 38);
                card.Paint += (s, e) =>
                {
                    using (var p = new Pen(Color.FromArgb(46, 86, 66)))
                        e.Graphics.DrawRectangle(p, 0, 0, card.Width - 1, card.Height - 1);
                };

                // Top-right compact icon row: [Copy] [x] [Play] [Folder]
                int btnSize = 24;
                int rightEdge = cardWidth - 8;
                int btnY = 6;

                var btnDelete = MakeIconBtn("\u2715", Color.FromArgb(54, 26, 28), Color.FromArgb(245, 178, 178), Color.FromArgb(116, 56, 60));
                btnDelete.Location = new Point(rightEdge - btnSize, btnY);
                btnDelete.Click += (s, e) => DeleteEntry(id);

                var btnCopy = MakeIconBtn("\u2398", Color.FromArgb(24, 52, 39), Color.FromArgb(206, 240, 222), Color.FromArgb(56, 102, 80));
                btnCopy.AccessibleName = "Copy complete transcript";
                btnCopy.Location = new Point(btnDelete.Left - btnSize - 4, btnY);
                btnCopy.Enabled = ready;
                btnCopy.Click += (s, e) => CopyEntry(id);

                int titleRight = btnCopy.Left - 8;
                if (audioAvail)
                {
                    var btnFolder = MakeIconBtn("\uD83D\uDCC1", Color.FromArgb(22, 46, 35), Color.FromArgb(196, 232, 212), Color.FromArgb(52, 96, 74));
                    btnFolder.Location = new Point(btnCopy.Left - btnSize - 4, btnY);
                    btnFolder.Click += (s, e) => OpenAudioAction(id, "open-folder");
                    card.Controls.Add(btnFolder);

                    var btnPlay = MakeIconBtn("\u25B6", Color.FromArgb(22, 46, 35), Color.FromArgb(196, 232, 212), Color.FromArgb(52, 96, 74));
                    btnPlay.Location = new Point(btnFolder.Left - btnSize - 4, btnY);
                    btnPlay.Click += (s, e) => OpenAudioAction(id, "play");
                    card.Controls.Add(btnPlay);

                    titleRight = btnPlay.Left - 8;
                }

                var lblTitle = new Label
                {
                    Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right,
                    Text = title,
                    ForeColor = Color.FromArgb(236, 250, 242),
                    Font = new Font("Segoe UI", 9.0f, FontStyle.Bold),
                    AutoSize = false,
                    AutoEllipsis = true,
                    Location = new Point(10, 8),
                    Size = new Size(Math.Max(110, titleRight - 10), 19),
                    BackColor = Color.Transparent,
                    Cursor = ready ? Cursors.Hand : Cursors.Default
                };

                // Full-width transcript body — optimal space!
                string preview = ready ? (text.Length > 260 ? text.Substring(0, 260) + "..." : text) : "Transcript pending";
                var bodyFont = new Font("Segoe UI", 8.8f);
                int bodyWidth = cardWidth - 20;
                Size measured = TextRenderer.MeasureText(
                    preview,
                    bodyFont,
                    new Size(bodyWidth, 72),
                    TextFormatFlags.WordBreak | TextFormatFlags.TextBoxControl);
                int bodyHeight = Math.Max(20, Math.Min(68, measured.Height + 3));

                var lblBody = new Label
                {
                    Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right,
                    Text = preview,
                    ForeColor = ready ? Color.FromArgb(204, 230, 216) : Color.FromArgb(228, 202, 128),
                    Font = bodyFont,
                    AutoSize = false,
                    AutoEllipsis = true,
                    Location = new Point(10, 32),
                    Size = new Size(bodyWidth, bodyHeight),
                    BackColor = Color.Transparent,
                    Cursor = ready ? Cursors.Hand : Cursors.Default
                };

                // Bottom single-line footer: [Insert on left] ... [Clip recording · time on right]
                int footY = lblBody.Bottom + 5;
                var lblInsert = new Label
                {
                    Name = "historyInsert",
                    AccessibleName = "Insert into active text field",
                    Text = ready ? "\u21B5 Insert" : "\u23F3 Waiting for transcription",
                    ForeColor = ready ? Color.FromArgb(132, 224, 178) : Color.FromArgb(172, 186, 176),
                    Font = new Font("Segoe UI", 8.1f, FontStyle.Bold),
                    AutoSize = false,
                    Location = new Point(ready ? 82 : 10, footY),
                    Size = new Size(ready ? 78 : 155, 18),
                    BackColor = Color.Transparent,
                    Cursor = ready ? Cursors.Hand : Cursors.Default
                };

                var lblMeta = new Label
                {
                    Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right,
                    Text = metaRight,
                    ForeColor = Color.FromArgb(132, 174, 152),
                    Font = new Font("Segoe UI", 7.8f),
                    AutoSize = false,
                    TextAlign = ContentAlignment.MiddleRight,
                    Location = new Point(166, footY),
                    Size = new Size(Math.Max(100, cardWidth - 176), 18),
                    BackColor = Color.Transparent,
                    Cursor = ready ? Cursors.Hand : Cursors.Default
                };

                card.Height = footY + 23;
                card.Controls.Add(lblTitle);
                card.Controls.Add(btnCopy);
                card.Controls.Add(btnDelete);
                card.Controls.Add(lblBody);
                card.Controls.Add(lblInsert);
                card.Controls.Add(lblMeta);

                if (ready)
                {
                    string capturedId = id;
                    EventHandler clickCopy = (s, e) => CopyEntry(capturedId);
                    var lblCopy = new Label
                    {
                        Name = "historyCopy",
                        AccessibleName = "Copy complete transcript",
                        Text = "\u2398 Copy",
                        ForeColor = Color.FromArgb(132, 224, 178),
                        Font = new Font("Segoe UI", 8.1f, FontStyle.Bold),
                        Location = new Point(10, footY),
                        Size = new Size(66, 18),
                        BackColor = Color.Transparent,
                        Cursor = Cursors.Hand
                    };
                    lblCopy.Click += clickCopy;
                    card.Controls.Add(lblCopy);
                    EventHandler enterHover = (s, e) => { card.BackColor = cardBgHover; };
                    EventHandler leaveHover = (s, e) => { card.BackColor = cardBgNormal; };
                    card.Click += clickCopy;
                    lblTitle.Click += clickCopy;
                    lblBody.Click += clickCopy;
                    lblInsert.Click += (s, e) => InsertEntry(capturedId);
                    lblMeta.Click += clickCopy;
                    card.MouseEnter += enterHover;
                    lblBody.MouseEnter += enterHover;
                    lblInsert.MouseEnter += enterHover;
                    card.MouseLeave += leaveHover;
                }

                _listPanel.Controls.Add(card);
            }
            _listPanel.ResumeLayout();
        }

        private static Button MakeIconBtn(string glyph, Color bg, Color fg, Color border)
        {
            var b = new Button
            {
                Text = glyph,
                Anchor = AnchorStyles.Top | AnchorStyles.Right,
                Size = new Size(24, 24),
                FlatStyle = FlatStyle.Flat,
                BackColor = bg,
                ForeColor = fg,
                Font = new Font("Segoe UI", 8.2f, FontStyle.Bold),
                Padding = new Padding(0),
                TextAlign = ContentAlignment.MiddleCenter,
                Cursor = Cursors.Hand,
                TabStop = false
            };
            b.FlatAppearance.BorderColor = border;
            return b;
        }

        private void CopyEntry(string id)
        {
            Dictionary<string, object> item = _cachedItems.Find(entry => PineApi.Str(entry, "id") == id);
            bool ok = PineApi.TryCopyHistoryText(item);
            _statusLabel.Text = ok ? "Copied complete transcript to clipboard." : "Could not copy. Try again when the clipboard is available.";
            if (ok && _onNotify != null) _onNotify("Copied complete transcript to clipboard.");
        }

        private void DeleteEntry(string id)
        {
            _statusLabel.Text = "Deleting entry...";
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var res = PineApi.Post("/history/" + Uri.EscapeDataString(id) + "/delete", null, 6000);
                if (!IsDisposed)
                {
                    BeginInvoke((Action)(() => RefreshFromApiAsync(false)));
                }
            });
        }

        private void OpenAudioAction(string id, string action)
        {
            _statusLabel.Text = action == "play" ? "Opening audio clip..." : "Opening recording folder...";
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var res = PineApi.Post("/history/" + Uri.EscapeDataString(id) + "/" + action, null, 15000);
                bool ok = PineApi.Bool(res, "ok");
                if (!IsDisposed)
                {
                    BeginInvoke((Action)(() =>
                    {
                        _statusLabel.Text = ok ? (action == "play" ? "Playing audio clip." : "Opened clip in Explorer.") : "Audio unavailable.";
                    }));
                }
            });
        }

        private void InsertEntry(string id)
        {
            bool restoreFocus = _tookFocusForSearch;
            IntPtr targetHwnd = _lastExternalHwnd;
            DismissOverlay();

            ThreadPool.QueueUserWorkItem(_ =>
            {
                if (restoreFocus && targetHwnd != IntPtr.Zero)
                {
                    NativeMethods.SetForegroundWindow(targetHwnd);
                    Thread.Sleep(35);
                }
                var res = PineApi.Post("/history/" + Uri.EscapeDataString(id) + "/insert", null, 6000);
                bool ok = PineApi.Bool(res, "ok");
                if (!ok) PineApi.Post("/history/" + Uri.EscapeDataString(id) + "/copy", null, 4000);
                if (!IsDisposed)
                {
                    BeginInvoke((Action)(() =>
                    {
                        if (_onNotify != null)
                            _onNotify(ok ? "Inserted transcript into active text field." : "Copied to clipboard (click a text field to paste).");
                    }));
                }
            });
        }
    }

    internal class WifiSetupForm : Form
    {
        private readonly ComboBox _ssidBox;
        private readonly TextBox _passBox;
        private readonly Button _autoBtn;
        private readonly Button _scanBtn;
        private readonly Button _joinBtn;
        private readonly Label _status;
        private readonly Action<string> _onNotify;

        public WifiSetupForm(Icon icon, Action<string> onNotify)
        {
            _onNotify = onNotify;
            Text = "Clip 5 GHz Wi-Fi Fast Sync Setup";
            Icon = icon;
            Size = new Size(416, 285);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            TopMost = true;
            BackColor = Color.FromArgb(13, 25, 20);
            ForeColor = Color.FromArgb(232, 244, 237);
            Font = new Font("Segoe UI", 9.2f);

            _autoBtn = new Button
            {
                Text = "\u26A1 1-Click Auto-Link to This PC's 5 GHz Wi-Fi",
                Location = new Point(14, 12),
                Size = new Size(372, 34),
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(24, 78, 56),
                ForeColor = Color.FromArgb(232, 255, 242),
                Font = new Font("Segoe UI", 9.3f, FontStyle.Bold),
                Cursor = Cursors.Hand
            };
            _autoBtn.FlatAppearance.BorderColor = Color.FromArgb(72, 178, 128);
            _autoBtn.Click += (s, e) => AutoLinkAsync();

            var lblInfo = new Label
            {
                Text = "Or choose another network below (password is stored only in Clip flash):",
                Location = new Point(14, 54),
                Size = new Size(374, 22),
                ForeColor = Color.FromArgb(156, 204, 180),
                Font = new Font("Segoe UI", 8.4f)
            };

            var lblSsid = new Label { Text = "5 GHz Wi-Fi Network (SSID):", Location = new Point(14, 80), AutoSize = true };
            _ssidBox = new ComboBox
            {
                Location = new Point(14, 100),
                Size = new Size(284, 26),
                BackColor = Color.FromArgb(10, 20, 15),
                ForeColor = Color.FromArgb(235, 247, 240)
            };

            _scanBtn = new Button
            {
                Text = "Scan",
                Location = new Point(306, 99),
                Size = new Size(80, 26),
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(26, 56, 42),
                ForeColor = Color.FromArgb(220, 246, 232)
            };
            _scanBtn.Click += (s, e) => ScanNetworksAsync();

            var lblPass = new Label { Text = "Wi-Fi Password (optional — auto-read if saved on PC):", Location = new Point(14, 134), AutoSize = true };
            _passBox = new TextBox
            {
                Location = new Point(14, 154),
                Size = new Size(372, 25),
                UseSystemPasswordChar = true,
                BackColor = Color.FromArgb(10, 20, 15),
                ForeColor = Color.FromArgb(235, 247, 240),
                BorderStyle = BorderStyle.FixedSingle
            };

            _status = new Label
            {
                Location = new Point(14, 188),
                Size = new Size(268, 44),
                ForeColor = Color.FromArgb(156, 214, 184),
                Text = "Click 1-Click Auto-Link above to connect seamlessly."
            };

            _joinBtn = new Button
            {
                Text = "Connect 5G",
                Location = new Point(290, 194),
                Size = new Size(96, 30),
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(30, 86, 56),
                ForeColor = Color.FromArgb(232, 255, 242),
                Font = new Font("Segoe UI", 9f, FontStyle.Bold)
            };
            _joinBtn.Click += (s, e) => JoinAsync();

            Controls.Add(_autoBtn);
            Controls.Add(lblInfo);
            Controls.Add(lblSsid);
            Controls.Add(_ssidBox);
            Controls.Add(_scanBtn);
            Controls.Add(lblPass);
            Controls.Add(_passBox);
            Controls.Add(_status);
            Controls.Add(_joinBtn);

            Shown += (s, e) => CheckExistingOrScanAsync();
        }

        private void AutoLinkAsync()
        {
            _autoBtn.Enabled = false;
            _joinBtn.Enabled = false;
            _status.Text = "Linking Clip to this PC's 5 GHz Wi-Fi automatically...";
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var res = PineApi.Post("/wifi/auto-join", new Dictionary<string, object>(), 65000);
                bool ok = PineApi.Bool(res, "ok");
                string ssid = PineApi.Str(res, "ssid");
                string ip = PineApi.Str(res, "sta_ip");
                string err = PineApi.Str(res, "error", "Could not auto-link Wi-Fi");
                if (!IsDisposed)
                {
                    BeginInvoke((Action)(() =>
                    {
                        _autoBtn.Enabled = true;
                        _joinBtn.Enabled = true;
                        if (ok)
                        {
                            string msg = string.Format("5 GHz Wi-Fi LIVE on {0} ({1})!", ssid, ip);
                            _status.Text = msg;
                            if (_onNotify != null) _onNotify(msg);
                            Close();
                        }
                        else
                        {
                            _status.Text = "Auto-link failed: " + err;
                        }
                    }));
                }
            });
        }

        private void CheckExistingOrScanAsync()
        {
            _status.Text = "Checking Clip 5 GHz Wi-Fi status...";
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var st = PineApi.Get("/wifi/status", 3000);
                bool up = st != null && PineApi.Bool(st, "sta_up");
                string curSsid = st != null ? PineApi.Str(st, "ssid") : "";
                string curIp = st != null ? PineApi.Str(st, "sta_ip") : "";
                if (!IsDisposed)
                {
                    BeginInvoke((Action)(() =>
                    {
                        if (up && !string.IsNullOrEmpty(curSsid))
                        {
                            if (!_ssidBox.Items.Contains(curSsid)) _ssidBox.Items.Add(curSsid);
                            _ssidBox.Text = curSsid;
                            _status.Text = string.Format("Already LIVE on {0} ({1})! Clips sync over 5G UDP.", curSsid, curIp);
                        }
                        else
                        {
                            ScanNetworksAsync();
                        }
                    }));
                }
            });
        }

        private void ScanNetworksAsync()
        {
            _scanBtn.Enabled = false;
            _status.Text = "Scanning nearby Wi-Fi on Clip (takes ~4s)...";
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var res = PineApi.Post("/wifi/scan", null, 30000);
                var nets = new List<string>();
                if (res != null && res.ContainsKey("networks"))
                {
                    foreach (var o in PineApi.Items(res, "networks"))
                    {
                        var d = o as Dictionary<string, object>;
                        if (d == null) continue;
                        string ssid = PineApi.Str(d, "ssid");
                        if (string.IsNullOrEmpty(ssid)) continue;
                        if (!PineApi.Bool(d, "joinable")) continue;
                        if (!nets.Contains(ssid)) nets.Add(ssid);
                    }
                }
                if (!IsDisposed)
                {
                    BeginInvoke((Action)(() =>
                    {
                        _scanBtn.Enabled = true;
                        _ssidBox.Items.Clear();
                        foreach (var n in nets) _ssidBox.Items.Add(n);
                        if (nets.Count > 0 && string.IsNullOrEmpty(_ssidBox.Text)) _ssidBox.SelectedIndex = 0;
                        _status.Text = nets.Count > 0
                            ? string.Format("Found {0} joinable networks (5 GHz listed first).", nets.Count)
                            : ("Scan returned no networks: " + PineApi.Str(res, "error", "type SSID manually"));
                    }));
                }
            });
        }

        private void JoinAsync()
        {
            string ssid = (_ssidBox.Text ?? "").Trim();
            string pass = _passBox.Text ?? "";
            if (string.IsNullOrEmpty(ssid))
            {
                AutoLinkAsync();
                return;
            }
            _joinBtn.Enabled = false;
            _autoBtn.Enabled = false;
            _status.Text = "Joining Clip to " + ssid + " (takes ~10-20s)...";
            ThreadPool.QueueUserWorkItem(_ =>
            {
                // If password field left blank, use saved Windows Wi-Fi key automatically!
                Dictionary<string, object> res;
                if (string.IsNullOrEmpty(pass))
                {
                    res = PineApi.Post("/wifi/auto-join", new Dictionary<string, object>
                    {
                        { "ssid", ssid },
                        { "force", true }
                    }, 65000);
                }
                else
                {
                    res = PineApi.Post("/wifi/join", new Dictionary<string, object>
                    {
                        { "ssid", ssid },
                        { "password", pass },
                        { "auto", true }
                    }, 65000);
                }
                bool ok = PineApi.Bool(res, "ok");
                string ip = PineApi.Str(res, "sta_ip");
                bool verified = PineApi.Bool(res, "udp_verified");
                double pingMs = PineApi.Num(res, "udp_ping_ms", -1);
                string err = PineApi.Str(res, "error", "Could not join network");
                if (!IsDisposed)
                {
                    BeginInvoke((Action)(() =>
                    {
                        _joinBtn.Enabled = true;
                        _autoBtn.Enabled = true;
                        if (ok)
                        {
                            string msg = verified
                                ? string.Format("5 GHz Wi-Fi LIVE at {0} ({1:0.0} ms UDP)!", ip, pingMs)
                                : ("Joined " + ssid + " (" + ip + ")");
                            _status.Text = msg;
                            if (_onNotify != null) _onNotify(msg);
                            Close();
                        }
                        else
                        {
                            _status.Text = "Failed: " + err;
                        }
                    }));
                }
            });
        }
    }

    // Per-user tray choices survive service updates and do not share the service's config file.
    internal sealed class PineLinkTrayPreferences
    {
        private readonly string _path;
        private Dictionary<string, object> _values = new Dictionary<string, object>();
        internal string LeftClick { get; private set; }

        internal PineLinkTrayPreferences(string path)
        {
            _path = path;
            LeftClick = "notebook";
            try
            {
                if (!File.Exists(path)) return;
                var values = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(path));
                if (values == null) return;
                _values = values;
                object action;
                if (values.TryGetValue("left_click", out action) && (action as string == "history" || action as string == "notebook"))
                    LeftClick = (string)action;
            }
            catch { } // An absent or unreadable old preference uses the new PineNote default.
        }

        internal void SetLeftClick(string action)
        {
            if (action != "notebook" && action != "history") throw new ArgumentException("Unknown tray action", "action");
            var values = new Dictionary<string, object>(_values);
            values["left_click"] = action;
            Directory.CreateDirectory(Path.GetDirectoryName(_path));
            string temporary = _path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllText(temporary, new JavaScriptSerializer().Serialize(values), new UTF8Encoding(false));
                if (File.Exists(_path)) File.Replace(temporary, _path, null);
                else File.Move(temporary, _path);
                _values = values;
                LeftClick = action;
            }
            finally
            {
                if (File.Exists(temporary)) File.Delete(temporary);
            }
        }

        internal void OpenLeftClick(Action notebook, Action history)
        {
            if (LeftClick == "history") history();
            else notebook();
        }
    }

    internal class PineLinkTrayContext : ApplicationContext
    {
        private readonly NotifyIcon _tray;
        private readonly ContextMenuStrip _menu;
        private readonly ToolStripMenuItem _statusHeader;
        private readonly ToolStripMenuItem _wifiItem;
        private readonly ToolStripMenuItem _rtcItem;
        private readonly ToolStripMenuItem _walkupItem;
        private readonly ToolStripMenuItem _liveLinkItem;
        private readonly ToolStripMenuItem _historyMenu;
        private readonly ToolStripMenuItem _notebookLinkItem;
        private readonly ToolStripMenuItem _clickNotebookItem;
        private readonly ToolStripMenuItem _clickHistoryItem;
        private readonly PineLinkTrayPreferences _preferences;
        private readonly ToolStripMenuItem _syncItem;
        private readonly ToolStripMenuItem _reinitItem;
        private readonly ToolStripMenuItem _startItem;
        private readonly ToolStripMenuItem _restartItem;
        private readonly ToolStripMenuItem _stopItem;
        private readonly System.Windows.Forms.Timer _pollTimer;

        private readonly Icon _iconReady;
        private readonly Icon _iconWarming;
        private readonly Icon _iconOffline;
        private PineLinkHistoryForm _historyForm;
        private readonly Thread _sseThread;
        private readonly Thread _notebookThread;
        private volatile bool _exiting;

        private bool _running;
        private bool _ready;
        private bool _pineboxConnected;
        private string _model = "";
        private string _liveLinkState = "idle";
        private bool _rtcActive;
        private bool _autoWalkup;
        private bool _wifiUp;
        private bool _wifiConfigured;
        private string _wifiSsid = "";
        private string _wifiIp = "";
        private bool _pollBusy;

        public PineLinkTrayContext()
        {
            _preferences = new PineLinkTrayPreferences(Path.Combine(DataDir(), "tray-settings.json"));
            _iconReady = PineTreeIconFactory.Create(
                Color.FromArgb(124, 242, 174),
                Color.FromArgb(40, 174, 108),
                Color.FromArgb(148, 104, 68),
                Color.FromArgb(90, 255, 160));
            _iconWarming = PineTreeIconFactory.Create(
                Color.FromArgb(242, 214, 126),
                Color.FromArgb(196, 152, 62),
                Color.FromArgb(140, 100, 68),
                Color.FromArgb(255, 212, 92));
            _iconOffline = PineTreeIconFactory.Create(
                Color.FromArgb(146, 162, 154),
                Color.FromArgb(92, 106, 99),
                Color.FromArgb(105, 86, 72),
                Color.FromArgb(236, 106, 94));

            _menu = new ContextMenuStrip { Renderer = new DarkMenuRenderer(), ShowImageMargin = false };
            _statusHeader = new ToolStripMenuItem("PineLink · Checking...") { Enabled = false, Font = new Font("Segoe UI", 9f, FontStyle.Bold) };
            _wifiItem = new ToolStripMenuItem("5 GHz Wi-Fi Fast Sync: Setup...", null, (s, e) => OnWifiMenuClick()) { Font = new Font("Segoe UI", 9f, FontStyle.Bold) };
            _rtcItem = new ToolStripMenuItem("Start Real-Time Stream (0ms BLE)", null, (s, e) => ToggleRtcStream());
            _walkupItem = new ToolStripMenuItem("Walk-Up Auto-Dictation: OFF", null, (s, e) => ToggleAutoWalkup());
            _liveLinkItem = new ToolStripMenuItem("Live Link: Checking...", null, (s, e) => ToggleLiveLink());

            _historyMenu = new ToolStripMenuItem("Clipboard history");
            _historyMenu.DropDownItems.Add(new ToolStripMenuItem("Open clipboard history...", null, (s, e) => OpenHistoryWindow()));
            _historyMenu.DropDownItems.Add(new ToolStripSeparator());
            _historyMenu.DropDownItems.Add(new ToolStripMenuItem("Loading recent transcripts...") { Enabled = false });
            _historyMenu.DropDownOpening += (s, e) => RefreshHistorySubmenuAsync();

            _syncItem = new ToolStripMenuItem("Sync && Transcribe Clip Now", null, (s, e) => SyncNow());
            _reinitItem = new ToolStripMenuItem("Reinitialize Pendant", null, (s, e) => ReinitializePendant())
            {
                ToolTipText = "Stops the music, gives up a stuck transcription and connects the pendant again. Recordings are kept."
            };
            var notebookItem = new ToolStripMenuItem("PineNote...", null, (s, e) => OpenNotebook()) { Font = new Font("Segoe UI", 9f, FontStyle.Bold) };
            _notebookLinkItem = new ToolStripMenuItem("Link this PC to PineNote", null, (s, e) => LinkNotebook());
            var profilerItem = new ToolStripMenuItem("3D Latency Profiler...", null, (s, e) => OpenUrl(PineApi.BaseUrl + "/profiler"));

            var clickMenu = new ToolStripMenuItem("Left-click opens");
            _clickNotebookItem = new ToolStripMenuItem("PineNote", null, (s, e) => SetTrayClickAction("notebook"))
                { Checked = _preferences.LeftClick == "notebook" };
            _clickHistoryItem = new ToolStripMenuItem("Clipboard history", null, (s, e) => SetTrayClickAction("history"))
                { Checked = _preferences.LeftClick == "history" };
            clickMenu.DropDownItems.Add(_clickNotebookItem);
            clickMenu.DropDownItems.Add(_clickHistoryItem);

            var manageMenu = new ToolStripMenuItem("Manage PineLink Service");
            _startItem = new ToolStripMenuItem("Start Service", null, (s, e) => StartService());
            _restartItem = new ToolStripMenuItem("Restart Service", null, (s, e) => RestartService());
            _stopItem = new ToolStripMenuItem("Stop Service", null, (s, e) => StopService());
            manageMenu.DropDownItems.Add(_startItem);
            manageMenu.DropDownItems.Add(_restartItem);
            manageMenu.DropDownItems.Add(_stopItem);
            manageMenu.DropDownItems.Add(new ToolStripSeparator());
            manageMenu.DropDownItems.Add(new ToolStripMenuItem("Configure Clip 5 GHz Wi-Fi...", null, (s, e) => OpenWifiSetupDialog()));
            manageMenu.DropDownItems.Add(new ToolStripMenuItem("Open Status JSON in Browser", null, (s, e) => OpenUrl(PineApi.BaseUrl + "/status")));
            manageMenu.DropDownItems.Add(new ToolStripMenuItem("Open PineLink Log", null, (s, e) => OpenLog()));
            manageMenu.DropDownItems.Add(new ToolStripMenuItem("Open PineLink Folder", null, (s, e) => OpenInstallDir()));
            manageMenu.DropDownItems.Add(new ToolStripMenuItem("Reinstall / Update Service", null, (s, e) => ReinstallService()));

            var exitTray = new ToolStripMenuItem("Hide Tray Icon (keep service running)", null, (s, e) => ExitTray(false));
            var stopAndExit = new ToolStripMenuItem("Stop Service && Exit", null, (s, e) => ExitTray(true));

            _menu.Items.Add(_statusHeader);
            _menu.Items.Add(notebookItem);
            _menu.Items.Add(_notebookLinkItem);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(_wifiItem);
            _menu.Items.Add(_rtcItem);
            _menu.Items.Add(_walkupItem);
            _menu.Items.Add(_liveLinkItem);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(_historyMenu);
            _menu.Items.Add(new ToolStripMenuItem("Desktop Widget On or Off", null, (s, e) =>
            {
                if (!NotebookWindow.Own("--widget=toggle")) ShowTip("The desktop widget comes with Pine Box Desktop, which is not on this PC.");
            }));
            _menu.Items.Add(new ToolStripMenuItem("Send Clipboard to Pine", null, (s, e) => SendToPine.Clip()));
            _menu.Items.Add(new ToolStripMenuItem("Add Send to Pine to Edge or Chrome...", null, (s, e) => AddToBrowser()));
            _menu.Items.Add(profilerItem);
            _menu.Items.Add(_syncItem);
            _menu.Items.Add(_reinitItem);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(clickMenu);
            _menu.Items.Add(manageMenu);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(exitTray);
            _menu.Items.Add(stopAndExit);
            _menu.Opening += (s, e) => PollHealthAsync();

            _tray = new NotifyIcon
            {
                Icon = _iconWarming,
                Text = "PineLink — Starting...",
                ContextMenuStrip = _menu,
                Visible = true
            };
            _tray.MouseClick += (s, e) =>
            {
                if (e.Button == MouseButtons.Left) _preferences.OpenLeftClick(LinkNotebook, OpenHistoryWindow);
            };

            // Pre-create & pre-warm the 0ms native Clipboard History overlay
            _historyForm = new PineLinkHistoryForm(_iconReady, ShowTip, ToggleRtcStream, AutoLinkWifiOneClick);
            _historyForm.PrewarmHandle();

            // Persistent SSE connection to PineLink for <5ms double-tap overlay triggers
            _notebookThread = new Thread(() =>
            {
                while (!_exiting)
                {
                    try { NotebookWindow.Track(); } catch { }
                    Thread.Sleep(500);
                }
            }) { IsBackground = true, Name = "NotebookWindow" };
            _notebookThread.Start();
            NotebookWindow.Own("--widget=start");

            _sseThread = new Thread(RunSseLoop) { IsBackground = true, Name = "PineLinkTraySSE" };
            _sseThread.Start();

            _pollTimer = new System.Windows.Forms.Timer { Interval = 4000 };
            _pollTimer.Tick += (s, e) => PollHealthAsync();
            _pollTimer.Start();
            PollHealthAsync();
        }

        private void RunSseLoop()
        {
            while (!_exiting)
            {
                try
                {
                    var req = (HttpWebRequest)WebRequest.Create(PineApi.BaseUrl + "/events?client=tray-overlay");
                    req.Method = "GET";
                    req.Timeout = 10000;
                    req.ReadWriteTimeout = 30000;
                    req.Accept = "text/event-stream";
                    req.Proxy = null;

                    using (var resp = (HttpWebResponse)req.GetResponse())
                    using (var sr = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                    {
                        string currentEvent = "";
                        var dataBuf = new StringBuilder();
                        string line;
                        while (!_exiting && (line = sr.ReadLine()) != null)
                        {
                            if (line.Length == 0)
                            {
                                if (!string.IsNullOrEmpty(currentEvent))
                                {
                                    DispatchSseEvent(currentEvent, dataBuf.ToString());
                                }
                                currentEvent = "";
                                dataBuf.Length = 0;
                            }
                            else if (line.StartsWith("event:"))
                            {
                                currentEvent = line.Substring(6).Trim();
                            }
                            else if (line.StartsWith("data:"))
                            {
                                if (dataBuf.Length > 0) dataBuf.Append('\n');
                                dataBuf.Append(line.Substring(5).Trim());
                            }
                        }
                    }
                }
                catch
                {
                    // Service restarting or unavailable; retry quickly
                }
                if (!_exiting) Thread.Sleep(1200);
            }
        }

        private void DispatchSseEvent(string eventName, string rawData)
        {
            if (_exiting) return;
            if (eventName == "notebook.open") { OpenNotebook(); return; }
            if (eventName == "reminder.due")
            {
                var due = PineApi.ParseJson(rawData);
                try { if (due != null && _historyForm != null) _historyForm.BeginInvoke((Action)(() => ReminderForm.Remind(due))); }
                catch (InvalidOperationException) { }
                return;
            }
            if (_historyForm == null || _historyForm.IsDisposed) return;
            try
            {
                if (eventName.StartsWith("send."))
                {
                    var sent = PineApi.ParseJson(rawData);
                    if (sent != null) _historyForm.BeginInvoke((Action)(() => ShowSending(eventName, sent)));
                    return;
                }
                if (eventName == "transcript.final" || eventName == "local_asr.transcribed")
                {
                    _historyForm.BeginInvoke((Action)(() =>
                    {
                        if (!_historyForm.IsDisposed && _historyForm.Visible) _historyForm.RefreshFromApiAsync(true);
                    }));
                }
            }
            catch { }
        }

        private readonly Dictionary<string, SendForm> _sending = new Dictionary<string, SendForm>();

        private void ShowSending(string what, Dictionary<string, object> d)
        {
            string key = PineApi.Str(d, "key");
            SendForm form;
            if (what == "send.started")
            {
                form = new SendForm(key, PineApi.Str(d, "label", "it"), _iconReady, OpenNotebook);
                form.FormClosed += (s, e) => _sending.Remove(key);
                _sending[key] = form;
                form.Show();
                return;
            }
            if (!_sending.TryGetValue(key, out form))
            {
                if (what == "send.failed") ShowTip("Not sent: " + PineApi.Str(d, "error"));  // its window was closed
                return;
            }
            if (what == "send.progress") form.Progress(PineApi.Num(d, "part"));
            else if (what == "send.done") form.Done(PineApi.Str(d, "id"), PineApi.Str(d, "title"), (int)PineApi.Num(d, "missed"));
            else if (what == "send.failed") form.Failed(PineApi.Str(d, "error"));
        }

        // Edge and Chrome draw their own right-click menus, so they need a small extension once.
        private void AddToBrowser()
        {
            string folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "PineLink", "send-to-pine");
            if (!Directory.Exists(folder)) folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "PineLink", "send-to-pine");
            if (!Directory.Exists(folder)) { ShowTip("PineLink has not made the extension yet. Try again in a moment."); return; }
            try { Clipboard.SetText(folder); } catch (ExternalException) { }
            try { Process.Start("msedge.exe", "edge://extensions/"); } catch (Exception) { }
            MessageBox.Show("Edge and Chrome only let you add this yourself, once:\n\n1. On the Extensions page (edge://extensions or chrome://extensions), turn on Developer mode.\n2. Choose Load unpacked.\n3. Paste this folder, which is on your clipboard, and choose Select Folder:\n\n"
                + folder + "\n\nAfter that, right-click text, links, pictures, films or a page and choose Send to Pine.", "Send to Pine in your browser", MessageBoxButtons.OK, MessageBoxIcon.Information);
        }

        private void ShowTip(string message)
        {
            try
            {
                _tray.BalloonTipTitle = "PineLink";
                _tray.BalloonTipText = message;
                _tray.ShowBalloonTip(2000);
            }
            catch { }
        }

        private void OpenHistoryWindow()
        {
            if (_historyForm == null || _historyForm.IsDisposed)
                _historyForm = new PineLinkHistoryForm(_iconReady, ShowTip, ToggleRtcStream, AutoLinkWifiOneClick);
            _historyForm.ShowNearClock();
        }

        private void SetTrayClickAction(string action)
        {
            try
            {
                _preferences.SetLeftClick(action);
                _clickNotebookItem.Checked = action == "notebook";
                _clickHistoryItem.Checked = action == "history";
            }
            catch
            {
                ShowTip("Could not save the tray preference. Your previous click action is still selected.");
            }
        }

        private void OpenWifiSetupDialog()
        {
            using (var dlg = new WifiSetupForm(_iconReady, ShowTip))
            {
                dlg.ShowDialog();
            }
            PollHealthAsync();
        }

        private void AutoLinkWifiOneClick()
        {
            ShowTip(_wifiUp ? "Turning Clip Wi-Fi OFF so recording works..." : "Linking Clip 5 GHz Wi-Fi (auto-off for recording)...");
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var res = PineApi.Post("/wifi/auto-join", new Dictionary<string, object>(), 65000);
                bool ok = PineApi.Bool(res, "ok");
                bool turnedOff = PineApi.Bool(res, "turned_off_for_recording");
                string ssid = PineApi.Str(res, "ssid");
                string err = PineApi.Str(res, "error", "Could not auto-link Wi-Fi");
                string msg = !ok
                    ? ("5 GHz link failed: " + err)
                    : (turnedOff
                        ? "Clip Wi-Fi OFF — ready to record & double-tap!"
                        : string.Format("5 GHz Wi-Fi saved ({0}) — Clip in IDLE ready to record!", ssid));
                try
                {
                    if (_historyForm != null && !_historyForm.IsDisposed && _historyForm.IsHandleCreated)
                        _historyForm.BeginInvoke((Action)(() => ShowTip(msg)));
                    else if (_menu != null && !_menu.IsDisposed && _menu.IsHandleCreated)
                        _menu.BeginInvoke((Action)(() => ShowTip(msg)));
                }
                catch { }
                PollHealthAsync();
            });
        }

        private void OnWifiMenuClick()
        {
            // Always 1-click seamless link/wake using this PC's saved Windows Wi-Fi key!
            AutoLinkWifiOneClick();
        }

        private void PollHealthAsync()
        {
            if (_pollBusy || _exiting) return;
            _pollBusy = true;
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var health = PineApi.Get("/health", 1500);
                var wifi = (health != null && PineApi.Bool(health, "ok")) ? PineApi.Get("/wifi/status", 1500) : null;
                try
                {
                    if (_historyForm != null && !_historyForm.IsDisposed && _historyForm.IsHandleCreated)
                    {
                        _historyForm.BeginInvoke((Action)(() => ApplyHealth(health, wifi)));
                    }
                    else if (_menu != null && !_menu.IsDisposed && _menu.IsHandleCreated)
                    {
                        _menu.BeginInvoke((Action)(() => ApplyHealth(health, wifi)));
                    }
                    else
                    {
                        ApplyHealth(health, wifi);
                    }
                }
                catch { }
                finally { _pollBusy = false; }
            });
        }

        private void ApplyHealth(Dictionary<string, object> health, Dictionary<string, object> wifi)
        {
            _running = health != null && PineApi.Bool(health, "ok") && PineApi.Str(health, "service") == "pineLink";
            _ready = _running && PineApi.Bool(health, "ready");
            SendToPine.Show(_running, _iconReady);
            bool loading = _running && PineApi.Bool(health, "loading");
            _pineboxConnected = _running && PineApi.Bool(health, "pinebox_connected");
            _model = _running ? PineApi.Str(health, "model") : "";
            _liveLinkState = _running ? PineApi.Str(health, "live_link_state", "idle") : "stopped";
            _rtcActive = _running && PineApi.Bool(health, "rtc_active");
            _autoWalkup = _running && health.ContainsKey("auto_walkup_rtc") && PineApi.Bool(health, "auto_walkup_rtc");
            _notebookLinkItem.Text = !_running ? "Start PineLink and open PineNote"
                : PineApi.Bool(health, "notebook_active_pc") ? "PineNote linked here - open session"
                : PineApi.Bool(health, "notebook_linked") ? "Use PineNote and pendant on this PC" : "Link this PC to PineNote";
            string rtcState = _running ? PineApi.Str(health, "rtc_state", "idle") : "stopped";

            _wifiConfigured = wifi != null && PineApi.Bool(wifi, "router_configured");
            _wifiUp = wifi != null && PineApi.Bool(wifi, "sta_up");
            _wifiSsid = wifi != null ? PineApi.Str(wifi, "ssid") : "";
            _wifiIp = wifi != null ? PineApi.Str(wifi, "sta_ip") : "";

            _wifiItem.Enabled = _running;
            if (!_running)
                _wifiItem.Text = "5 GHz Wi-Fi Burst Sync: Service offline";
            else if (_wifiUp)
                _wifiItem.Text = "Turn Clip Wi-Fi OFF (Unlock Record Button)";
            else if (_wifiConfigured)
                _wifiItem.Text = "5 GHz Burst Sync: Ready (" + _wifiSsid + " · Wi-Fi Off for Recording)";
            else
                _wifiItem.Text = "1-Click Link Clip to PC 5 GHz Wi-Fi";

            _rtcItem.Enabled = _running;
            _rtcItem.Text = !_running
                ? "Real-Time Stream: Service offline"
                : (_rtcActive ? "Stop Real-Time Stream (" + rtcState + ")" : "Start Real-Time Stream (0ms BLE)");
            _walkupItem.Enabled = _running;
            _walkupItem.Text = "Walk-Up Auto-Dictation: " + (_autoWalkup ? "ON (click to disable)" : "OFF (click to enable)");

            if (_historyForm != null && !_historyForm.IsDisposed)
                _historyForm.UpdateTransportState(_rtcActive, _wifiUp, _wifiSsid);

            string shortModel = string.IsNullOrEmpty(_model) ? "Spark GPU" : _model.Replace("handy/", "");
            if (!_running)
            {
                _tray.Icon = _iconOffline;
                SetTrayText("PineLink — Service stopped (right-click to start)");
                _statusHeader.Text = "PineLink · Stopped";
                _liveLinkItem.Text = "Live Link: Service offline";
                _liveLinkItem.Enabled = false;
            }
            else if (_ready)
            {
                _tray.Icon = _iconReady;
                SetTrayText("PineLink — Running · 0ms Overlay" + (_wifiUp ? " · 5G Wi-Fi" : ""));
                _statusHeader.Text = "PineLink · Running (" + shortModel + ")";
                _liveLinkItem.Enabled = true;
                _liveLinkItem.Text = _pineboxConnected
                    ? "Live Link: Active via PineBox (Claim PC)"
                    : (_liveLinkState == "armed" || _liveLinkState == "recording" || _liveLinkState == "processing"
                        ? "Live Link: Armed (" + _liveLinkState + ") · Click to disable"
                        : "Live Link: Idle · Click to arm standalone");
            }
            else
            {
                _tray.Icon = _iconWarming;
                SetTrayText(loading ? "PineLink — Warming Parakeet V3..." : "PineLink — Running (Spark GPU)");
                _statusHeader.Text = loading ? "PineLink · Warming Parakeet V3..." : "PineLink · Running (Spark GPU)";
                _liveLinkItem.Enabled = true;
                _liveLinkItem.Text = _pineboxConnected ? "Live Link: Active via PineBox" : "Live Link: " + _liveLinkState;
            }

            _startItem.Enabled = !_running;
            _restartItem.Enabled = true;
            _stopItem.Enabled = _running;
            _syncItem.Enabled = _running;
        }

        private void SetTrayText(string text)
        {
            if (text.Length > 63) text = text.Substring(0, 60) + "...";
            _tray.Text = text;
        }

        private void RefreshHistorySubmenuAsync()
        {
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var res = PineApi.Get("/history?limit=12&offset=0&q=", 3500);
                var items = new List<Dictionary<string, object>>();
                foreach (var o in PineApi.Items(res, "items"))
                    if (o is Dictionary<string, object>) items.Add((Dictionary<string, object>)o);
                if (_menu.IsHandleCreated)
                    _menu.BeginInvoke((Action)(() => PopulateHistorySubmenu(items, res != null)));
            });
        }

        private void PopulateHistorySubmenu(List<Dictionary<string, object>> items, bool ok)
        {
            _historyMenu.DropDownItems.Clear();
            _historyMenu.DropDownItems.Add(new ToolStripMenuItem("Open clipboard history...", null, (s, e) => OpenHistoryWindow())
            {
                Font = new Font("Segoe UI", 9f, FontStyle.Bold)
            });
            _historyMenu.DropDownItems.Add(new ToolStripSeparator());

            if (!ok)
            {
                _historyMenu.DropDownItems.Add(new ToolStripMenuItem("Service offline — start PineLink first") { Enabled = false });
                return;
            }
            if (items.Count == 0)
            {
                _historyMenu.DropDownItems.Add(new ToolStripMenuItem("No saved transcripts yet") { Enabled = false });
                return;
            }
            foreach (var entry in items)
            {
                string text = PineApi.Str(entry, "text").Replace("\r", " ").Replace("\n", " ").Trim();
                bool ready = PineApi.Bool(entry, "transcript_ready") && !string.IsNullOrEmpty(text);
                string label = ready
                    ? (text.Length > 58 ? text.Substring(0, 58) + "..." : text)
                    : "(Transcript pending) " + PineApi.Str(entry, "title");
                var mi = new ToolStripMenuItem(label.Replace("&", "&&")) { Enabled = ready };
                mi.ToolTipText = "Click to copy full transcript to clipboard";
                mi.Click += (s, e) =>
                {
                    ShowTip(PineApi.TryCopyHistoryText(entry) ? "Copied transcript to clipboard."
                        : "Could not copy the transcript. Try again.");
                };
                _historyMenu.DropDownItems.Add(mi);
            }
        }

        private void ToggleAutoWalkup()
        {
            bool next = !_autoWalkup;
            ThreadPool.QueueUserWorkItem(_ =>
            {
                PineApi.Post("/rtc/auto", new Dictionary<string, object> { { "enabled", next } }, 5000);
                if (_menu.IsHandleCreated) _menu.BeginInvoke((Action)(() => ShowTip(next ? "Walk-Up Auto-Dictation ENABLED." : "Walk-Up Auto-Dictation disabled.")));
                Thread.Sleep(250);
                PollHealthAsync();
            });
        }

        private void ToggleRtcStream()
        {
            bool stop = _rtcActive;
            ShowTip(stop ? "Stopping Real-Time Stream..." : "Connecting Real-Time Stream (0ms BLE)...");
            ThreadPool.QueueUserWorkItem(_ =>
            {
                if (stop)
                {
                    PineApi.Post("/rtc/stop", null, 8000);
                    if (_menu.IsHandleCreated) _menu.BeginInvoke((Action)(() => ShowTip("Real-Time Stream stopped.")));
                }
                else
                {
                    var res = PineApi.Post("/rtc/start", new Dictionary<string, object> { { "silence_seconds", 0.9 } }, 28000);
                    bool ok = PineApi.Bool(res, "ok");
                    string msg = ok
                        ? "Real-Time Stream LIVE — speak into Clip to type instantly!"
                        : ("Could not start stream: " + PineApi.Str(res, "error", "Clip offline/busy"));
                    if (_menu.IsHandleCreated) _menu.BeginInvoke((Action)(() => ShowTip(msg)));
                }
                Thread.Sleep(300);
                PollHealthAsync();
            });
        }

        private void ToggleLiveLink()
        {
            ThreadPool.QueueUserWorkItem(_ =>
            {
                if (_pineboxConnected)
                {
                    PineApi.Post("/live-link/claim", null, 4000);
                    if (_menu.IsHandleCreated) _menu.BeginInvoke((Action)(() => ShowTip("Claimed Live Link on this computer.")));
                }
                else if (_liveLinkState == "armed" || _liveLinkState == "recording" || _liveLinkState == "processing")
                {
                    PineApi.Post("/live-link/disable", new Dictionary<string, object> { { "keep_wanted", false } }, 4000);
                    if (_menu.IsHandleCreated) _menu.BeginInvoke((Action)(() => ShowTip("Standalone Live Link disabled.")));
                }
                else
                {
                    PineApi.Post("/live-link/enable", null, 5000);
                    if (_menu.IsHandleCreated) _menu.BeginInvoke((Action)(() => ShowTip("Standalone Live Link armed.")));
                }
                Thread.Sleep(350);
                PollHealthAsync();
            });
        }

        private void ReinitializePendant()
        {
            _reinitItem.Enabled = false;
            ShowTip("Reinitializing the pendant...");
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var got = PineApi.Post("/pendant/reinitialize", null, 25000);
                object said;
                string text = got != null && got.TryGetValue("message", out said) && said != null
                    ? said.ToString() : "PineLink did not answer. Use Manage PineLink Service > Restart Service.";
                if (_menu.IsHandleCreated) _menu.BeginInvoke((Action)(() => { _reinitItem.Enabled = true; ShowTip(text); }));
                PollHealthAsync();
            });
        }

        private void SyncNow()
        {
            ThreadPool.QueueUserWorkItem(_ =>
            {
                PineApi.Post("/sync", null, 5000);
                if (_menu.IsHandleCreated) _menu.BeginInvoke((Action)(() => ShowTip("Triggered fast Clip sync & transcription.")));
            });
        }

        private static string InstallDir()
        {
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "PineLink");
        }

        private static string DataDir()
        {
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "PineLink");
        }

        // The Windows service brings PineLink back when it stops, unless it was stopped here.
        private static void MarkStopped(bool stopped)
        {
            try
            {
                string mark = Path.Combine(DataDir(), "stopped");
                if (stopped) File.WriteAllText(mark, "Stopped from the tray icon.");
                else File.Delete(mark);
            }
            catch { }
        }

        private void StartService()
        {
            ThreadPool.QueueUserWorkItem(_ =>
            {
                MarkStopped(false);
                try
                {
                    var psi = new ProcessStartInfo("schtasks.exe", "/run /tn PineLink")
                    {
                        UseShellExecute = false,
                        CreateNoWindow = true
                    };
                    var p = Process.Start(psi);
                    if (p != null) p.WaitForExit(4000);
                    if (p == null || p.ExitCode != 0)
                    {
                        string dir = InstallDir();
                        string pyCfg = Path.Combine(dir, "python_path.txt");
                        string py = File.Exists(pyCfg) ? File.ReadAllText(pyCfg).Trim() : "pythonw.exe";
                        string pyw = Path.Combine(Path.GetDirectoryName(py) ?? "", "pythonw.exe");
                        if (!File.Exists(pyw)) pyw = py;
                        Process.Start(new ProcessStartInfo(pyw, "\"" + Path.Combine(dir, "pinelink_service.py") + "\"")
                        {
                            WorkingDirectory = dir,
                            UseShellExecute = false,
                            CreateNoWindow = true
                        });
                    }
                }
                catch { }
                Thread.Sleep(1500);
                PollHealthAsync();
            });
        }

        private void StopService()
        {
            ThreadPool.QueueUserWorkItem(_ =>
            {
                MarkStopped(true);
                try
                {
                    Process.Start(new ProcessStartInfo("powershell.exe",
                        "-NoProfile -Command \"Get-CimInstance Win32_Process -Filter \\\"Name='python.exe' OR Name='pythonw.exe'\\\" | Where-Object { $_.CommandLine -like '*pinelink_service.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }\"")
                    {
                        UseShellExecute = false,
                        CreateNoWindow = true
                    }).WaitForExit(5000);
                }
                catch { }
                Thread.Sleep(600);
                PollHealthAsync();
            });
        }

        private void RestartService()
        {
            ThreadPool.QueueUserWorkItem(_ =>
            {
                StopService();
                Thread.Sleep(1000);
                StartService();
            });
        }

        private void ReinstallService()
        {
            string[] candidates = {
                Path.Combine(InstallDir(), "install-pinelink.ps1"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "PineBoxDesktop", "runner", "desktop", "pinelink", "install-pinelink.ps1"),
                @"\\10.89.1.246\ehm_eckx\pineSpeak\pinelink\windows\install-pinelink.ps1"
            };
            string installer = null;
            foreach (string c in candidates) { if (File.Exists(c)) { installer = c; break; } }
            if (installer == null) { ShowTip("Installer script not found."); return; }
            ShowTip("Reinstalling PineLink service...");
            ThreadPool.QueueUserWorkItem(_ =>
            {
                try
                {
                    var p = Process.Start(new ProcessStartInfo("powershell.exe",
                        "-NoProfile -ExecutionPolicy Bypass -File \"" + installer + "\"")
                    {
                        UseShellExecute = false,
                        CreateNoWindow = true
                    });
                    if (p != null) p.WaitForExit(60000);
                }
                catch { }
                PollHealthAsync();
            });
        }

        private static void OpenUrl(string url)
        {
            try { Process.Start(new ProcessStartInfo(url) { UseShellExecute = true }); } catch { }
        }

        // Its own window, without tabs or an address bar, when Edge is there.
        private static int _notebookOpening;

        private void LinkNotebook()
        {
            if (!_running) StartService();
            OpenNotebook();
        }

        // One notebook window: bring back the open one, or start it and put it in front.
        internal static void OpenNotebook()
        {
            if (Interlocked.Exchange(ref _notebookOpening, 1) == 1) return;
            ThreadPool.QueueUserWorkItem(_ =>
            {
                try
                {
                    // Pair with Pine Box's saved sign-in, then make this PC the
                    // destination before a pendant tap or a dictation arrives.
                    Dictionary<string, object> session = null;
                    for (int i = 0; i < 12; i++)
                    {
                        session = PineApi.Post("/notebook/api/local/session", new Dictionary<string, object> { { "open", false } }, 35000, true);
                        if (session != null) break;
                        if (PineApi.Get("/health", 1000) != null) break;
                        Thread.Sleep(350);
                    }
                    if (session == null || !PineApi.Bool(session, "ok"))
                    {
                        MessageBox.Show(PineApi.Str(session, "detail", "PineLink could not open a PineNote session. Start PineLink and sign in to Pine Box on this computer, then try again."),
                            "PineNote", MessageBoxButtons.OK, MessageBoxIcon.Information);
                        return;
                    }
                    IntPtr window = NotebookWindow.Find();
                    if (window == IntPtr.Zero)
                    {
                        // Edge reopens an app window where it was, but loses the place when the address
                        // has dots in it, as 127.0.0.1 does.
                        string url = PineApi.BaseUrl.Replace("//127.0.0.1", "//localhost") + "/notebook";
                        bool own = NotebookWindow.Own("--notebook");
                        if (!own) try { Process.Start(new ProcessStartInfo("msedge.exe", "--app=" + url + NotebookWindow.OwnProfile()) { UseShellExecute = true }); }
                        catch { OpenUrl(url); return; }
                        for (int i = 0; i < 100 && window == IntPtr.Zero; i++)
                        {
                            Thread.Sleep(80);
                            window = NotebookWindow.Find();
                        }
                        if (window != IntPtr.Zero) NotebookWindow.Track();
                    }
                    if (window != IntPtr.Zero) BringToFront(window);
                }
                catch { }
                finally { Interlocked.Exchange(ref _notebookOpening, 0); }
            });
        }

        // Windows lets only the program that had the last input change the front window.
        // An empty key press counts as input and reaches no program as a key.
        private static void BringToFront(IntPtr window)
        {
            if (NativeMethods.IsIconic(window)) NativeMethods.ShowWindow(window, 9);
            for (int i = 0; i < 4 && NativeMethods.GetForegroundWindow() != window; i++)
            {
                NativeMethods.keybd_event(0, 0, 0, UIntPtr.Zero);
                NativeMethods.keybd_event(0, 0, 2, UIntPtr.Zero);
                NativeMethods.SetForegroundWindow(window);
                Thread.Sleep(60);
            }
            if (NativeMethods.GetForegroundWindow() == window) return;
            // Refused: at least lift it above the other windows, without the keyboard.
            const uint noMoveSizeActivate = 0x0002 | 0x0001 | 0x0010;
            NativeMethods.SetWindowPos(window, NativeMethods.HWND_TOPMOST, 0, 0, 0, 0, noMoveSizeActivate);
            NativeMethods.SetWindowPos(window, new IntPtr(-2), 0, 0, 0, 0, noMoveSizeActivate);
        }

        private static void OpenLog()
        {
            string log = Path.Combine(DataDir(), "pinelink.log");
            if (File.Exists(log))
                try { Process.Start(new ProcessStartInfo("notepad.exe", "\"" + log + "\"") { UseShellExecute = true }); } catch { }
        }

        private static void OpenInstallDir()
        {
            string dir = InstallDir();
            if (Directory.Exists(dir))
                try { Process.Start(new ProcessStartInfo("explorer.exe", "\"" + dir + "\"") { UseShellExecute = true }); } catch { }
        }

        private void ExitTray(bool stopServiceFirst)
        {
            _exiting = true;
            _pollTimer.Stop();
            SendToPine.Show(false, null);
            _tray.Visible = false;
            _tray.Dispose();
            if (_historyForm != null && !_historyForm.IsDisposed) _historyForm.Dispose();
            if (stopServiceFirst)
            {
                MarkStopped(true);
                try
                {
                    Process.Start(new ProcessStartInfo("powershell.exe",
                        "-NoProfile -Command \"Get-CimInstance Win32_Process -Filter \\\"Name='python.exe' OR Name='pythonw.exe'\\\" | Where-Object { $_.CommandLine -like '*pinelink_service.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }\"")
                    {
                        UseShellExecute = false,
                        CreateNoWindow = true
                    }).WaitForExit(4000);
                }
                catch { }
            }
            ExitThread();
        }
    }
}
