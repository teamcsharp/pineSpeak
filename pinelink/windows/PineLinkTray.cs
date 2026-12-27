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

    internal static class PineApi
    {
        public static readonly string BaseUrl =
            (Environment.GetEnvironmentVariable("PINELINK_URL") ?? "http://127.0.0.1:8189").TrimEnd('/');
        private static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };

        public static Dictionary<string, object> Get(string path, int timeoutMs = 2000)
        {
            return Request("GET", path, null, timeoutMs);
        }

        public static Dictionary<string, object> Post(string path, object body = null, int timeoutMs = 4000)
        {
            return Request("POST", path, body ?? new Dictionary<string, object>(), timeoutMs);
        }

        private static Dictionary<string, object> Request(string method, string path, object body, int timeoutMs)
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

                // Subtle dark outline halo so the pine tree pops cleanly on both light and dark Windows taskbars
                using (var outlinePen = new Pen(Color.FromArgb(190, 9, 20, 15), 2.4f) { LineJoin = LineJoin.Round })
                using (var trunkBrush = new SolidBrush(trunkColor))
                using (var darkBrush = new SolidBrush(foliageDark))
                using (var lightBrush = new SolidBrush(foliageLight))
                {
                    // Trunk
                    var trunk = new RectangleF(13.2f, 23.0f, 5.6f, 7.2f);
                    g.FillRectangle(new SolidBrush(Color.FromArgb(180, 10, 18, 14)), trunk.X - 0.8f, trunk.Y - 0.5f, trunk.Width + 1.6f, trunk.Height + 1.2f);
                    g.FillRectangle(trunkBrush, trunk);

                    // Three layered pine tree tiers (bottom, middle, top)
                    PointF[] bottomTier = { new PointF(16f, 11.5f), new PointF(28.2f, 24.8f), new PointF(3.8f, 24.8f) };
                    PointF[] midTier = { new PointF(16f, 6.2f), new PointF(25.8f, 18.2f), new PointF(6.2f, 18.2f) };
                    PointF[] topTier = { new PointF(16f, 1.5f), new PointF(22.8f, 11.8f), new PointF(9.2f, 11.8f) };

                    g.DrawPolygon(outlinePen, bottomTier);
                    g.FillPolygon(darkBrush, bottomTier);
                    g.DrawPolygon(outlinePen, midTier);
                    g.FillPolygon(darkBrush, midTier);
                    g.DrawPolygon(outlinePen, topTier);
                    g.FillPolygon(lightBrush, topTier);

                    // Subtle left-side highlight facets for depth
                    PointF[] midHighlight = { new PointF(16f, 6.5f), new PointF(16f, 17.8f), new PointF(6.8f, 17.8f) };
                    PointF[] botHighlight = { new PointF(16f, 11.8f), new PointF(16f, 24.4f), new PointF(4.4f, 24.4f) };
                    using (var hiBrush = new SolidBrush(Color.FromArgb(85, foliageLight)))
                    {
                        g.FillPolygon(hiBrush, botHighlight);
                        g.FillPolygon(hiBrush, midHighlight);
                    }

                    // Status dot in bottom-right corner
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
                try
                {
                    return (Icon)Icon.FromHandle(hIcon).Clone();
                }
                finally
                {
                    DestroyIcon(hIcon);
                }
            }
        }
    }

    internal class DarkMenuRenderer : ToolStripProfessionalRenderer
    {
        public DarkMenuRenderer() : base(new DarkColorTable()) { }

        protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e)
        {
            if (e.Item.Enabled)
                e.TextColor = Color.FromArgb(232, 245, 238);
            else
                e.TextColor = Color.FromArgb(142, 179, 160);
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

    internal class PineLinkHistoryForm : Form
    {
        private readonly TextBox _searchBox;
        private readonly Button _syncBtn;
        private readonly Button _refreshBtn;
        private readonly Label _statusLabel;
        private readonly FlowLayoutPanel _listPanel;
        private readonly System.Windows.Forms.Timer _debounce;
        private List<Dictionary<string, object>> _items = new List<Dictionary<string, object>>();
        private readonly Action<string> _onNotify;

        public PineLinkHistoryForm(Icon icon, Action<string> onNotify)
        {
            _onNotify = onNotify;
            Text = "PineLink — Transcript History";
            Icon = icon;
            Size = new Size(430, 540);
            MinimumSize = new Size(340, 360);
            StartPosition = FormStartPosition.Manual;
            FormBorderStyle = FormBorderStyle.SizableToolWindow;
            TopMost = true;
            BackColor = Color.FromArgb(12, 24, 19);
            ForeColor = Color.FromArgb(232, 244, 237);
            Font = new Font("Segoe UI", 9.5f);
            KeyPreview = true;
            KeyDown += (s, e) => { if (e.KeyCode == Keys.Escape) Hide(); };

            var topBar = new Panel { Dock = DockStyle.Top, Height = 46, Padding = new Padding(10, 9, 10, 7), BackColor = Color.FromArgb(16, 32, 25) };
            _searchBox = new TextBox
            {
                Dock = DockStyle.Fill,
                BackColor = Color.FromArgb(11, 22, 17),
                ForeColor = Color.FromArgb(235, 247, 240),
                BorderStyle = BorderStyle.FixedSingle,
                Font = new Font("Segoe UI", 10f)
            };
            SetCueBanner(_searchBox, "Filter transcripts...");

            _syncBtn = MakeBtn("Sync", 58);
            _syncBtn.Dock = DockStyle.Right;
            _syncBtn.Click += (s, e) => TriggerSync();

            var spacer = new Panel { Dock = DockStyle.Right, Width = 6 };
            _refreshBtn = MakeBtn("Refresh", 66);
            _refreshBtn.Dock = DockStyle.Right;
            _refreshBtn.Click += (s, e) => LoadHistoryAsync();

            var spacer2 = new Panel { Dock = DockStyle.Right, Width = 6 };
            topBar.Controls.Add(_searchBox);
            topBar.Controls.Add(spacer2);
            topBar.Controls.Add(_syncBtn);
            topBar.Controls.Add(spacer);
            topBar.Controls.Add(_refreshBtn);

            _statusLabel = new Label
            {
                Dock = DockStyle.Top,
                Height = 26,
                Padding = new Padding(12, 4, 12, 0),
                ForeColor = Color.FromArgb(156, 206, 180),
                BackColor = Color.FromArgb(15, 30, 23),
                Text = "Loading transcripts..."
            };

            _listPanel = new FlowLayoutPanel
            {
                Dock = DockStyle.Fill,
                AutoScroll = true,
                FlowDirection = FlowDirection.TopDown,
                WrapContents = false,
                Padding = new Padding(8),
                BackColor = Color.FromArgb(11, 22, 17)
            };
            _listPanel.SizeChanged += (s, e) => ResizeCards();

            Controls.Add(_listPanel);
            Controls.Add(_statusLabel);
            Controls.Add(topBar);

            _debounce = new System.Windows.Forms.Timer { Interval = 240 };
            _debounce.Tick += (s, e) => { _debounce.Stop(); LoadHistoryAsync(); };
            _searchBox.TextChanged += (s, e) => { _debounce.Stop(); _debounce.Start(); };

            FormClosing += (s, e) =>
            {
                if (e.CloseReason == CloseReason.UserClosing)
                {
                    e.Cancel = true;
                    Hide();
                }
            };
        }

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, string lParam);

        private static void SetCueBanner(TextBox tb, string text)
        {
            tb.HandleCreated += (s, e) =>
            {
                try { SendMessage(tb.Handle, 0x1501, (IntPtr)1, text); } catch { }
            };
        }

        private static Button MakeBtn(string text, int width)
        {
            var b = new Button
            {
                Text = text,
                Width = width,
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(26, 54, 41),
                ForeColor = Color.FromArgb(214, 245, 228),
                Cursor = Cursors.Hand,
                Font = new Font("Segoe UI", 8.75f, FontStyle.Bold)
            };
            b.FlatAppearance.BorderColor = Color.FromArgb(62, 112, 87);
            b.FlatAppearance.MouseOverBackColor = Color.FromArgb(38, 78, 59);
            return b;
        }

        public void ShowNearClock()
        {
            var wa = Screen.PrimaryScreen.WorkingArea;
            Location = new Point(Math.Max(wa.Left + 8, wa.Right - Width - 12), Math.Max(wa.Top + 8, wa.Bottom - Height - 12));
            Show();
            Activate();
            LoadHistoryAsync();
        }

        private void TriggerSync()
        {
            _statusLabel.Text = "Syncing & transcribing latest Clip recordings...";
            ThreadPool.QueueUserWorkItem(_ =>
            {
                PineApi.Post("/sync", null, 5000);
                Thread.Sleep(1200);
                if (!IsDisposed) BeginInvoke((Action)(() => LoadHistoryAsync()));
            });
        }

        public void LoadHistoryAsync()
        {
            string q = (_searchBox.Text ?? "").Trim();
            _statusLabel.Text = string.IsNullOrEmpty(q) ? "Loading latest transcripts..." : "Searching \"" + q + "\"...";
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var res = PineApi.Get("/history?limit=30&offset=0&q=" + Uri.EscapeDataString(q), 5000);
                var list = new List<Dictionary<string, object>>();
                int total = 0;
                if (res != null && res.ContainsKey("items"))
                {
                    if (res.ContainsKey("total") && res["total"] != null)
                        try { total = Convert.ToInt32(res["total"]); } catch { }
                    var raw = res["items"] as object[];
                    if (raw != null)
                    {
                        foreach (var obj in raw)
                        {
                            var d = obj as Dictionary<string, object>;
                            if (d != null) list.Add(d);
                        }
                    }
                }
                if (!IsDisposed)
                {
                    BeginInvoke((Action)(() => RenderItems(list, total, res != null)));
                }
            });
        }

        private void ResizeCards()
        {
            int w = Math.Max(260, _listPanel.ClientSize.Width - 22);
            foreach (Control c in _listPanel.Controls) c.Width = w;
        }

        private void RenderItems(List<Dictionary<string, object>> list, int total, bool ok)
        {
            _items = list;
            _listPanel.SuspendLayout();
            _listPanel.Controls.Clear();
            if (!ok)
            {
                _statusLabel.Text = "PineLink service unreachable — start PineLink from the tray menu.";
                _listPanel.ResumeLayout();
                return;
            }
            _statusLabel.Text = list.Count == 0
                ? "No matching transcripts."
                : string.Format("Showing {0} of {1} transcripts · Click Copy or Insert", list.Count, total);

            int cardWidth = Math.Max(260, _listPanel.ClientSize.Width - 22);
            foreach (var item in list)
            {
                string id = PineApi.Str(item, "id");
                string title = PineApi.Str(item, "title", "Saved transcript");
                string text = PineApi.Str(item, "text").Trim();
                bool ready = PineApi.Bool(item, "transcript_ready") && !string.IsNullOrEmpty(text);

                var card = new Panel
                {
                    Width = cardWidth,
                    BackColor = Color.FromArgb(19, 38, 29),
                    Padding = new Padding(10, 8, 10, 8),
                    Margin = new Padding(0, 0, 0, 7)
                };
                card.Paint += (s, e) =>
                {
                    using (var p = new Pen(Color.FromArgb(46, 82, 65)))
                        e.Graphics.DrawRectangle(p, 0, 0, card.Width - 1, card.Height - 1);
                };

                var lblTitle = new Label
                {
                    Text = title.Length > 72 ? title.Substring(0, 72) + "..." : title,
                    ForeColor = Color.FromArgb(228, 245, 236),
                    Font = new Font("Segoe UI", 9.2f, FontStyle.Bold),
                    AutoSize = false,
                    Location = new Point(10, 7),
                    Size = new Size(cardWidth - 20, 20),
                    AutoEllipsis = true
                };

                string preview = ready ? (text.Length > 180 ? text.Substring(0, 180) + "..." : text) : "Transcript pending";
                var lblBody = new Label
                {
                    Text = preview,
                    ForeColor = ready ? Color.FromArgb(196, 222, 208) : Color.FromArgb(220, 198, 134),
                    Font = new Font("Segoe UI", 8.8f),
                    AutoSize = false,
                    Location = new Point(10, 28),
                    Size = new Size(cardWidth - 20, 42)
                };

                var btnCopy = MakeBtn("Copy", 58);
                btnCopy.Height = 24;
                btnCopy.Location = new Point(10, 74);
                btnCopy.Enabled = ready;
                btnCopy.Click += (s, e) => CopyEntry(id);

                var btnInsert = MakeBtn("Insert into field", 108);
                btnInsert.Height = 24;
                btnInsert.Location = new Point(74, 74);
                btnInsert.Enabled = ready;
                btnInsert.Click += (s, e) => InsertEntry(id);

                card.Height = 106;
                card.Controls.Add(lblTitle);
                card.Controls.Add(lblBody);
                card.Controls.Add(btnCopy);
                card.Controls.Add(btnInsert);
                _listPanel.Controls.Add(card);
            }
            _listPanel.ResumeLayout();
        }

        private void CopyEntry(string id)
        {
            _statusLabel.Text = "Copying transcript...";
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var res = PineApi.Post("/history/" + Uri.EscapeDataString(id) + "/copy", null, 5000);
                bool ok = PineApi.Bool(res, "ok");
                if (!IsDisposed)
                {
                    BeginInvoke((Action)(() =>
                    {
                        _statusLabel.Text = ok ? "Copied transcript to clipboard." : "Could not copy transcript.";
                        if (ok && _onNotify != null) _onNotify("Copied transcript to clipboard.");
                    }));
                }
            });
        }

        private void InsertEntry(string id)
        {
            Hide();
            ThreadPool.QueueUserWorkItem(_ =>
            {
                Thread.Sleep(120);
                var res = PineApi.Post("/history/" + Uri.EscapeDataString(id) + "/insert", null, 6000);
                bool ok = PineApi.Bool(res, "ok");
                if (!ok) PineApi.Post("/history/" + Uri.EscapeDataString(id) + "/copy", null, 4000);
                if (!IsDisposed)
                {
                    BeginInvoke((Action)(() =>
                    {
                        if (_onNotify != null)
                            _onNotify(ok ? "Inserted transcript into active text field." : "Copied to clipboard (focus a text field to insert).");
                    }));
                }
            });
        }
    }

    internal class PineLinkTrayContext : ApplicationContext
    {
        private readonly NotifyIcon _tray;
        private readonly ContextMenuStrip _menu;
        private readonly ToolStripMenuItem _statusHeader;
        private readonly ToolStripMenuItem _rtcItem;
        private readonly ToolStripMenuItem _walkupItem;
        private readonly ToolStripMenuItem _liveLinkItem;
        private readonly ToolStripMenuItem _historyMenu;
        private readonly ToolStripMenuItem _syncItem;
        private readonly ToolStripMenuItem _startItem;
        private readonly ToolStripMenuItem _restartItem;
        private readonly ToolStripMenuItem _stopItem;
        private readonly System.Windows.Forms.Timer _pollTimer;

        private readonly Icon _iconReady;
        private readonly Icon _iconWarming;
        private readonly Icon _iconOffline;
        private PineLinkHistoryForm _historyForm;

        private bool _running;
        private bool _ready;
        private bool _pineboxConnected;
        private string _model = "";
        private string _liveLinkState = "idle";
        private bool _rtcActive;
        private bool _autoWalkup = true;
        private bool _pollBusy;

        public PineLinkTrayContext()
        {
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
            _rtcItem = new ToolStripMenuItem("Start Real-Time Stream (0ms BLE)", null, (s, e) => ToggleRtcStream()) { Font = new Font("Segoe UI", 9f, FontStyle.Bold) };
            _walkupItem = new ToolStripMenuItem("Walk-Up Auto-Dictation: ON", null, (s, e) => ToggleAutoWalkup());
            _liveLinkItem = new ToolStripMenuItem("Live Link: Checking...", null, (s, e) => ToggleLiveLink());

            _historyMenu = new ToolStripMenuItem("Transcript History");
            _historyMenu.DropDownItems.Add(new ToolStripMenuItem("Open History Window...", null, (s, e) => OpenHistoryWindow()));
            _historyMenu.DropDownItems.Add(new ToolStripSeparator());
            _historyMenu.DropDownItems.Add(new ToolStripMenuItem("Loading recent transcripts...") { Enabled = false });
            _historyMenu.DropDownOpening += (s, e) => RefreshHistorySubmenuAsync();

            _syncItem = new ToolStripMenuItem("Sync && Transcribe Clip Now", null, (s, e) => SyncNow());
            var profilerItem = new ToolStripMenuItem("3D Latency Profiler...", null, (s, e) => OpenUrl(PineApi.BaseUrl + "/profiler"));

            var manageMenu = new ToolStripMenuItem("Manage PineLink Service");
            _startItem = new ToolStripMenuItem("Start Service", null, (s, e) => StartService());
            _restartItem = new ToolStripMenuItem("Restart Service", null, (s, e) => RestartService());
            _stopItem = new ToolStripMenuItem("Stop Service", null, (s, e) => StopService());
            manageMenu.DropDownItems.Add(_startItem);
            manageMenu.DropDownItems.Add(_restartItem);
            manageMenu.DropDownItems.Add(_stopItem);
            manageMenu.DropDownItems.Add(new ToolStripSeparator());
            manageMenu.DropDownItems.Add(new ToolStripMenuItem("Open Status JSON in Browser", null, (s, e) => OpenUrl(PineApi.BaseUrl + "/status")));
            manageMenu.DropDownItems.Add(new ToolStripMenuItem("Open PineLink Log", null, (s, e) => OpenLog()));
            manageMenu.DropDownItems.Add(new ToolStripMenuItem("Open PineLink Folder", null, (s, e) => OpenInstallDir()));
            manageMenu.DropDownItems.Add(new ToolStripMenuItem("Reinstall / Update Service", null, (s, e) => ReinstallService()));

            var exitTray = new ToolStripMenuItem("Hide Tray Icon (keep service running)", null, (s, e) => ExitTray(false));
            var stopAndExit = new ToolStripMenuItem("Stop Service && Exit", null, (s, e) => ExitTray(true));

            _menu.Items.Add(_statusHeader);
            _menu.Items.Add(_rtcItem);
            _menu.Items.Add(_walkupItem);
            _menu.Items.Add(_liveLinkItem);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(_historyMenu);
            _menu.Items.Add(profilerItem);
            _menu.Items.Add(_syncItem);
            _menu.Items.Add(new ToolStripSeparator());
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
                if (e.Button == MouseButtons.Left) OpenHistoryWindow();
            };

            _pollTimer = new System.Windows.Forms.Timer { Interval = 4000 };
            _pollTimer.Tick += (s, e) => PollHealthAsync();
            _pollTimer.Start();
            PollHealthAsync();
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
                _historyForm = new PineLinkHistoryForm(_iconReady, ShowTip);
            _historyForm.ShowNearClock();
        }

        private void PollHealthAsync()
        {
            if (_pollBusy) return;
            _pollBusy = true;
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var health = PineApi.Get("/health", 1500);
                try
                {
                    if (_menu != null && !_menu.IsDisposed)
                    {
                        var ctrl = _menu;
                        if (ctrl.IsHandleCreated)
                            ctrl.BeginInvoke((Action)(() => ApplyHealth(health)));
                        else
                            ApplyHealth(health);
                    }
                }
                catch { }
                finally { _pollBusy = false; }
            });
        }

        private void ApplyHealth(Dictionary<string, object> health)
        {
            _running = health != null && PineApi.Bool(health, "ok") && PineApi.Str(health, "service") == "pineLink";
            _ready = _running && PineApi.Bool(health, "ready");
            bool loading = _running && PineApi.Bool(health, "loading");
            _pineboxConnected = _running && PineApi.Bool(health, "pinebox_connected");
            _model = _running ? PineApi.Str(health, "model") : "";
            _liveLinkState = _running ? PineApi.Str(health, "live_link_state", "idle") : "stopped";
            _rtcActive = _running && PineApi.Bool(health, "rtc_active");
            _autoWalkup = !_running || !health.ContainsKey("auto_walkup_rtc") || PineApi.Bool(health, "auto_walkup_rtc");
            string rtcState = _running ? PineApi.Str(health, "rtc_state", "idle") : "stopped";
            _rtcItem.Enabled = _running;
            _rtcItem.Text = !_running
                ? "Real-Time Stream: Service offline"
                : (_rtcActive
                    ? "Stop Real-Time Stream (" + rtcState + ")"
                    : "Start Real-Time Stream (0ms BLE)");
            _walkupItem.Enabled = _running;
            _walkupItem.Text = "Walk-Up Auto-Dictation: " + (_autoWalkup ? "ON (click to disable)" : "OFF (click to enable)");

            string shortModel = string.IsNullOrEmpty(_model) ? "Spark fallback" : _model.Replace("handy/", "");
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
                SetTrayText("PineLink — Running · " + shortModel);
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
                SetTrayText(loading ? "PineLink — Warming Parakeet V3..." : "PineLink — Running (Spark fallback)");
                _statusHeader.Text = loading ? "PineLink · Warming Parakeet V3..." : "PineLink · Running (Spark)";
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
                if (res != null && res.ContainsKey("items"))
                {
                    var raw = res["items"] as object[];
                    if (raw != null)
                        foreach (var o in raw)
                            if (o is Dictionary<string, object>) items.Add((Dictionary<string, object>)o);
                }
                if (_menu.IsHandleCreated)
                    _menu.BeginInvoke((Action)(() => PopulateHistorySubmenu(items, res != null)));
            });
        }

        private void PopulateHistorySubmenu(List<Dictionary<string, object>> items, bool ok)
        {
            _historyMenu.DropDownItems.Clear();
            _historyMenu.DropDownItems.Add(new ToolStripMenuItem("Open Full History Window...", null, (s, e) => OpenHistoryWindow())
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
                string id = PineApi.Str(entry, "id");
                string text = PineApi.Str(entry, "text").Replace("\r", " ").Replace("\n", " ").Trim();
                bool ready = PineApi.Bool(entry, "transcript_ready") && !string.IsNullOrEmpty(text);
                string label = ready
                    ? (text.Length > 58 ? text.Substring(0, 58) + "..." : text)
                    : "(Transcript pending) " + PineApi.Str(entry, "title");
                var mi = new ToolStripMenuItem(label.Replace("&", "&&")) { Enabled = ready };
                mi.ToolTipText = "Click to copy full transcript to clipboard";
                string capturedId = id;
                mi.Click += (s, e) =>
                {
                    ThreadPool.QueueUserWorkItem(_ =>
                    {
                        var res = PineApi.Post("/history/" + Uri.EscapeDataString(capturedId) + "/copy", null, 4000);
                        if (PineApi.Bool(res, "ok") && _menu.IsHandleCreated)
                            _menu.BeginInvoke((Action)(() => ShowTip("Copied transcript to clipboard.")));
                    });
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

        private void StartService()
        {
            ThreadPool.QueueUserWorkItem(_ =>
            {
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
            _pollTimer.Stop();
            _tray.Visible = false;
            _tray.Dispose();
            if (_historyForm != null && !_historyForm.IsDisposed) _historyForm.Dispose();
            if (stopServiceFirst)
            {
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
