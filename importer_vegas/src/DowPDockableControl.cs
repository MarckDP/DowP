using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Windows.Forms;
using ScriptPortal.Vegas;

namespace DowPImporter
{
    /// <summary>El panel. Mismo aspecto y mismos ajustes que el de Adobe (importer_adobe).</summary>
    public class DowPDockableControl : DockableControl
    {
        // El fondo es el de VEGAS, para que el panel se camufle con él.
        internal static readonly Color Back = Color.FromArgb(45, 45, 45), Raised = Color.FromArgb(57, 57, 57), Hover = Color.FromArgb(74, 74, 74),
            Line = Color.FromArgb(72, 72, 72), Text1 = Color.FromArgb(224, 224, 224), Text2 = Color.FromArgb(204, 204, 204), Dim = Color.FromArgb(160, 160, 160),
            Accent = Color.FromArgb(185, 230, 64), Good = Color.FromArgb(64, 214, 107), Warn = Color.FromArgb(216, 201, 74), Bad = Color.FromArgb(255, 107, 95);

        private readonly Vegas appVegas;
        private readonly ToolTip toolTip = new ToolTip();
        private readonly Timer poll = new Timer { Interval = 3000 };
        private readonly Panel mainView = new Panel(), settingsView = new Panel { Visible = false, AutoScroll = true };
        private readonly List<Control> settings = new List<Control>();
        private Label lblLog, lblTitle, lblPasteFolder, lblDowPPath, lblVersion;
        private PanelButton btnSettings, btnPaste, btnSend, btnLink, btnTimeline, btnImages, btnBack, btnFolder, btnFind, btnBrowse;
        private RadioButton optProject, optFixed;
        private CheckBox chkPasteTimeline, chkAutoLink;
        private TextBox txtBin;
        private readonly Timer clearLog = new Timer();
        private Color dotColor = Bad;
        private Rectangle dot;
        private Font bold;
        private bool filling;

        // Se leen desde el hilo que atiende a DowP: no se le pregunta al control.
        public bool AddToTimeline { get; private set; }
        public bool ImportImages { get; private set; }
        public bool IsConnected { get; private set; }
        public bool IsLinked { get; private set; }

        public event EventHandler SendToDowPRequested;
        public event EventHandler ToggleLinkRequested;
        public event EventHandler PasteRequested;
        public event EventHandler CheckRequested;

        public DowPDockableControl(Vegas vegas) : base("DowPImporterDock")
        {
            appVegas = vegas;
            DisplayName = "DowP Importer";
            DefaultDockWindowStyle = DockWindowStyle.Docked;
            DefaultFloatingSize = new Size(270, 110);
            MinimumSize = new Size(46, 46);
            BackColor = Back;
            ForeColor = Text1;
            Font = new Font("Segoe UI", 9F);
            bold = new Font(Font, FontStyle.Bold);
            AddToTimeline = PanelConfig.Flag("timeline_vegas", true);
            ImportImages = PanelConfig.Flag("images_vegas", true);

            BuildMain();
            BuildSettings();
            Controls.Add(mainView);
            Controls.Add(settingsView);
            settingsView.HandleCreated += (s, e) => SetWindowTheme(settingsView.Handle, "DarkMode_Explorer", null); // su barra, oscura
            SetLinkedState(false, false);
            poll.Tick += (s, e) => CheckRequested?.Invoke(this, EventArgs.Empty);
            poll.Start();
            clearLog.Tick += (s, e) => { clearLog.Stop(); lblLog.Text = keptLog; };
        }

        protected override void Dispose(bool disposing)
        {
            ReleaseKeyboard();
            if (disposing) { poll.Dispose(); clearLog.Dispose(); toolTip.Dispose(); bold.Dispose(); }
            base.Dispose(disposing);
        }

        [System.Runtime.InteropServices.DllImport("uxtheme.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
        private static extern int SetWindowTheme(IntPtr window, string app, string ids);

        // --- La vista normal ---

        private void BuildMain()
        {
            mainView.Paint += (s, e) =>
            {
                e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
                using (var brush = new SolidBrush(dotColor)) e.Graphics.FillEllipse(brush, dot);
            };
            mainView.MouseMove += (s, e) =>
            {
                string tip = Rectangle.Inflate(dot, U(6), U(6)).Contains(e.Location) ? status : "";
                if (toolTip.GetToolTip(mainView) != tip) toolTip.SetToolTip(mainView, tip);
            };
            lblLog = new Label { ForeColor = Color.FromArgb(180, 180, 180) };
            btnSettings = Icon("settings", "Ajustes", (s, e) => ShowSettings(true));
            btnPaste = Icon("content_paste", "Importa la imagen o los archivos que copiaste (Ctrl+V)", (s, e) => PasteRequested?.Invoke(this, EventArgs.Empty));
            btnSend = Icon("send", "Enviar selección a DowP", (s, e) => SendToDowPRequested?.Invoke(this, EventArgs.Empty));
            btnLink = Icon("power", "Abrir DowP", (s, e) =>
            {
                if (IsConnected) ToggleLinkRequested?.Invoke(this, EventArgs.Empty);
                else LaunchDowP();
            });
            btnLink.MouseUp += (s, e) => { if (e.Button == MouseButtons.Right) LaunchDowP(); };
            btnTimeline = Icon("movie", "Añadir a la línea de tiempo activa", (s, e) =>
            {
                AddToTimeline = !AddToTimeline;
                Remember("timeline_vegas", AddToTimeline);
                ShowToggles();
            });
            btnImages = Icon("image", "Añadir también las imágenes a la línea de tiempo", (s, e) =>
            {
                ImportImages = !ImportImages;
                Remember("images_vegas", ImportImages);
                ShowToggles();
            });
            mainView.Controls.AddRange(new Control[] { btnPaste, btnSend, btnLink, btnTimeline, btnImages, btnSettings, lblLog });
            ShowToggles();
        }

        private PanelButton Icon(string icon, string tip, EventHandler onClick)
        {
            var button = new PanelButton { IconName = icon };
            toolTip.SetToolTip(button, Texts.T(tip));
            button.AccessibleName = Texts.T(tip);
            button.Click += onClick;
            return button;
        }

        private void ShowToggles()
        {
            btnTimeline.On = AddToTimeline;
            btnImages.On = AddToTimeline && ImportImages;
            btnImages.Enabled = AddToTimeline;
        }

        private void Remember(string key, object value)
        {
            if (!PanelConfig.Save(key, value)) SetLog(Texts.T("No se pudieron guardar los ajustes."), Bad);
        }

        /// <summary>Medidas para la escala de la pantalla.</summary>
        private int U(int value) { return (int)Math.Round(value * (DeviceDpi / 96.0)); }

        protected override void OnLayout(LayoutEventArgs e)
        {
            base.OnLayout(e);
            if (settingsView == null || btnBack == null) return;
            mainView.Bounds = settingsView.Bounds = ClientRectangle;
            // Una fila de iconos, que baja de línea cuando no cabe; si es más alto que ancho, en columna.
            var buttons = new[] { btnPaste, btnSend, btnLink, btnTimeline, btnImages, btnSettings };
            int edge = U(6), gap = U(4), size = U(30), right = ClientSize.Width - U(2), x = edge, y = edge;
            bool column = ClientSize.Height > ClientSize.Width && ClientSize.Height >= edge + U(20) + buttons.Length * (size + gap);
            dot = new Rectangle(x + U(2), y + U(10), U(10), U(10));
            x += U(20);
            if (column || x + size > right)
            {
                if (column) edge = Math.Max(0, (ClientSize.Width - size) / 2);
                dot = new Rectangle(edge + U(10), y, U(10), U(10));
                x = edge;
                y += U(16);
            }
            foreach (var button in buttons)
            {
                if (x > edge && (column || x + size > right)) { x = edge; y += size + gap; }
                button.SetBounds(x, y, size, size);
                x += size + gap;
            }
            edge = U(6);
            lblLog.TextAlign = column ? ContentAlignment.TopCenter : ContentAlignment.TopLeft;
            y += size + gap + U(2);
            lblLog.SetBounds(edge, y, Math.Max(0, ClientSize.Width - 2 * edge), Math.Max(0, ClientSize.Height - y));
            mainView.Invalidate();
            if (settingsView.Visible) ArrangeSettings();
        }

        // --- Ajustes ---

        private void BuildSettings()
        {
            btnBack = Icon("arrow_back", "Volver", (s, e) => ShowSettings(false));
            btnBack.Plain = true;
            lblTitle = new Label { Text = Texts.T("Ajustes"), Font = bold, TextAlign = ContentAlignment.MiddleLeft };
            settingsView.Controls.Add(btnBack);
            settingsView.Controls.Add(lblTitle);

            Heading("Imágenes pegadas");
            optProject = Option(new RadioButton(), "Junto al proyecto");
            optFixed = Option(new RadioButton(), "Siempre en esta carpeta");
            lblPasteFolder = Add(new Label { AutoEllipsis = true, ForeColor = Dim });
            btnFolder = TextButton("Elegir…", (s, e) => ChoosePasteFolder());
            chkPasteTimeline = Option(new CheckBox(), "Pegar en la línea de tiempo");
            Heading("Al importar");
            Add(new Label { Text = Texts.T("Carpeta en el proyecto") });
            txtBin = Add(new TextBox { MaxLength = 60, BackColor = Raised, ForeColor = Color.White, BorderStyle = BorderStyle.FixedSingle });
            Heading("Conexión");
            chkAutoLink = Option(new CheckBox(), "Vincular al abrir el panel");
            toolTip.SetToolTip(chkAutoLink, Texts.T("Si no hay otro editor vinculado"));
            Heading("DowP");
            lblDowPPath = Add(new Label { AutoEllipsis = true, ForeColor = Dim });
            btnFind = TextButton("Detectar", (s, e) =>
            {
                string found = FindDowP(false);
                if (found != null) Remember("dowpPath", found);
                FillSettings();
                if (found == null) lblDowPPath.Text = Texts.T("No está en las carpetas habituales");
            });
            btnBrowse = TextButton("Buscar…", (s, e) => BrowseDowP());
            lblVersion = Add(new Label { ForeColor = Warn });

            optProject.Click += (s, e) => { Remember("pasteFolder", ""); FillSettings(); };
            optFixed.Click += (s, e) => ChoosePasteFolder();
            chkPasteTimeline.CheckedChanged += (s, e) => { if (!filling) Remember("pasteTimeline", chkPasteTimeline.Checked); };
            chkAutoLink.CheckedChanged += (s, e) => { if (!filling) Remember("autoLink", chkAutoLink.Checked); };
            txtBin.Leave += (s, e) => { Remember("binName", txtBin.Text.Trim()); FillSettings(); };
        }

        private T Add<T>(T control) where T : Control
        {
            settings.Add(control);
            settingsView.Controls.Add(control);
            return control;
        }

        private void Heading(string text)
        {
            Add(new Label { Text = Texts.T(text), Font = bold, ForeColor = Dim, Tag = "title" });
        }

        private T Option<T>(T button, string text) where T : ButtonBase
        {
            button.Text = Texts.T(text);
            button.TextAlign = ContentAlignment.TopLeft;
            if (button is CheckBox box) box.CheckAlign = ContentAlignment.TopLeft;
            if (button is RadioButton radio) radio.CheckAlign = ContentAlignment.TopLeft;
            button.Cursor = Cursors.Hand;
            return Add(button);
        }

        private PanelButton TextButton(string text, EventHandler onClick)
        {
            var button = new PanelButton { Label = Texts.T(text), AccessibleName = Texts.T(text) };
            button.Click += onClick;
            return Add(button);
        }

        private void ArrangeSettings()
        {
            settingsView.SuspendLayout();
            settingsView.AutoScrollPosition = Point.Empty;
            int edge = U(8), inner = Math.Max(U(60), ClientSize.Width - 2 * edge - SystemInformation.VerticalScrollBarWidth), y = edge;
            btnBack.SetBounds(edge, y, U(26), U(26));
            lblTitle.SetBounds(edge + U(32), y, inner - U(32), U(26));
            y += U(30);
            foreach (Control control in settings)
            {
                if (control is PanelButton)
                {
                    int wide = TextRenderer.MeasureText(((PanelButton)control).Label, Font).Width + U(18);
                    if (control == btnBrowse) control.SetBounds(btnFind.Right + U(6), btnFind.Top, wide, U(26));
                    else { control.SetBounds(edge, y, wide, U(26)); y += U(32); }
                    continue;
                }
                bool title = (control.Tag as string) == "title", tick = control is ButtonBase;
                if (title) y += U(8);
                int height = control is TextBox ? control.Height
                    : control is Label label && label.AutoEllipsis ? U(18)
                    : TextRenderer.MeasureText(control.Text, control.Font, new Size(inner - (tick ? U(20) : 0), 0), TextFormatFlags.WordBreak).Height + U(tick ? 6 : 3);
                control.SetBounds(edge, y, inner, height);
                y += height + U(tick ? 1 : 4);
            }
            settingsView.ResumeLayout();
        }

        private void FillSettings()
        {
            filling = true;
            string folder = PanelConfig.Text("pasteFolder");
            optProject.Checked = folder == "";
            optFixed.Checked = folder != "";
            lblPasteFolder.Text = folder != "" ? folder : Texts.T("En la carpeta «{0}»", Texts.T("Pegados"));
            toolTip.SetToolTip(lblPasteFolder, lblPasteFolder.Text);
            chkPasteTimeline.Checked = PanelConfig.Flag("pasteTimeline", true);
            chkAutoLink.Checked = PanelConfig.Flag("autoLink", false);
            txtBin.Text = PanelConfig.Text("binName", "DowP Imports");
            lblDowPPath.Text = FindDowP(true) ?? Texts.T("No se ha encontrado DowP");
            toolTip.SetToolTip(lblDowPPath, lblDowPPath.Text);
            filling = false;
            ArrangeSettings();
        }

        private void ShowSettings(bool open)
        {
            settingsView.Visible = open;
            mainView.Visible = !open;
            if (open) FillSettings();
            else btnPaste.Focus();
        }

        private void ChoosePasteFolder()
        {
            using (var dialog = new FolderBrowserDialog { Description = Texts.T("Dónde guardar las imágenes pegadas"), SelectedPath = PanelConfig.Text("pasteFolder") })
            {
                if (dialog.ShowDialog(this) == DialogResult.OK) Remember("pasteFolder", dialog.SelectedPath);
            }
            FillSettings();
        }

        private void BrowseDowP()
        {
            using (var dialog = new OpenFileDialog { Filter = "DowP.exe|DowP.exe", Title = Texts.T("Selecciona {0}", "DowP.exe") })
            {
                if (dialog.ShowDialog(this) == DialogResult.OK) Remember("dowpPath", dialog.FileName);
            }
            FillSettings();
        }

        /// <summary>DowP avisa si espera otra versión de este panel.</summary>
        public void SetOutdated(bool old)
        {
            OnUi(() =>
            {
                string text = old ? Texts.T("El panel es de otra versión que DowP. Reinstálalo en DowP, en Ajustes > Integraciones.") : "";
                if (lblVersion.Text == text) return;
                lblVersion.Text = text;
                if (old) SetLog(text, Warn);
                if (settingsView.Visible) ArrangeSettings();
            });
        }

        // --- Teclado ---

        // VEGAS se queda con las teclas antes de que lleguen a los controles de una extensión (Ctrl+V pegaría en su
        // línea de tiempo): se miran antes que él, solo en este hilo y solo si el foco está en el panel.
        private delegate IntPtr KeyboardHook(int code, IntPtr key, IntPtr info);
        [System.Runtime.InteropServices.DllImport("user32.dll")]
        private static extern IntPtr SetWindowsHookEx(int kind, KeyboardHook callback, IntPtr module, uint thread);
        [System.Runtime.InteropServices.DllImport("user32.dll")]
        private static extern bool UnhookWindowsHookEx(IntPtr hook);
        [System.Runtime.InteropServices.DllImport("user32.dll")]
        private static extern IntPtr CallNextHookEx(IntPtr hook, int code, IntPtr key, IntPtr info);
        [System.Runtime.InteropServices.DllImport("kernel32.dll")]
        private static extern uint GetCurrentThreadId();
        private KeyboardHook onKey; // guardada aquí para que no la recoja la memoria
        private IntPtr hook;

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            if (hook != IntPtr.Zero) return;
            onKey = OnKey;
            hook = SetWindowsHookEx(2, onKey, IntPtr.Zero, GetCurrentThreadId());
        }

        private void ReleaseKeyboard()
        {
            if (hook != IntPtr.Zero) UnhookWindowsHookEx(hook);
            hook = IntPtr.Zero;
        }

        private IntPtr OnKey(int code, IntPtr key, IntPtr info)
        {
            if (code == 0 && (Keys)(int)key is Keys pressed && (pressed == Keys.V || pressed == Keys.Escape) && ContainsFocus)
            {
                bool paste = pressed == Keys.V && ModifierKeys == Keys.Control && !txtBin.Focused, back = pressed == Keys.Escape && settingsView.Visible;
                if (paste || back)
                {
                    bool down = (info.ToInt64() & 0xC0000000) == 0; // ni al soltarla ni al repetirse
                    if (down && paste) BeginInvoke(new Action(() => PasteRequested?.Invoke(this, EventArgs.Empty)));
                    if (down && back) BeginInvoke(new Action(() => ShowSettings(false)));
                    return (IntPtr)1;
                }
            }
            return CallNextHookEx(hook, code, key, info);
        }

        // --- Estado ---

        private void OnUi(Action action)
        {
            if (IsDisposed) return;
            if (InvokeRequired) Invoke(action);
            else action();
        }

        public void SetLinkedState(bool isConnected, bool isLinked, string message = null, string other = null)
        {
            OnUi(() =>
            {
                IsConnected = isConnected;
                IsLinked = isConnected && isLinked;
                dotColor = !isConnected ? Bad : IsLinked ? Good : Warn;
                status = !isConnected ? Texts.T("DowP está cerrado") : IsLinked ? Texts.T("Vinculado con DowP")
                    : other != null ? Texts.T("Vinculado con {0}", other) : Texts.T("Sin vincular");
                if (isConnected) launching = DateTime.MinValue;
                btnLink.Fill = !isConnected ? (launching > DateTime.Now ? Busy : (Color?)null) : IsLinked ? Linked : other != null ? Elsewhere : Ready;
                btnLink.IconName = !isConnected ? "power" : IsLinked ? "check_circle" : "link";
                toolTip.SetToolTip(btnSend, Texts.T(isConnected ? "Enviar selección a DowP" : "Enviar selección a DowP (lo abre)"));
                toolTip.SetToolTip(btnLink, Texts.T(!isConnected ? "Abrir DowP" : IsLinked ? "Vinculado: pulsa para desvincular"
                    : other != null ? "Traer el vínculo a este editor" : "Vincular con DowP")
                    + (isConnected ? "\n" + Texts.T("Clic derecho: ver DowP") : ""));
                mainView.Invalidate(Rectangle.Inflate(dot, 2, 2));
                if (!string.IsNullOrEmpty(message)) SetLog(message);
            });
        }

        private string status = "", keptLog = "";
        private DateTime launching = DateTime.MinValue;
        // El botón de DowP se llena según el estado: se ve de reojo, más que el punto.
        private static readonly Color Busy = Color.FromArgb(52, 152, 219), Ready = Color.FromArgb(38, 128, 235),
            Elsewhere = Color.FromArgb(224, 138, 0), Linked = Color.FromArgb(31, 168, 85);

        public void SetLog(string message) { SetLog(message, Color.FromArgb(180, 180, 180)); }

        /// <summary>Solo lo que hay que leer: errores y avisos. Se quita solo, salvo `keep`.
        /// Que algo salió bien lo dice el botón (ShowDone).</summary>
        public void SetLog(string message, Color color, bool keep = false)
        {
            OnUi(() =>
            {
                clearLog.Stop();
                if (keep) keptLog = message;
                lblLog.ForeColor = color;
                lblLog.Text = message;
                if (keep) return;
                clearLog.Interval = 8000;
                clearLog.Start();
            });
        }

        public enum Did { Paste, Send, Import }

        /// <summary>Un visto en el botón, o en rojo si falló.</summary>
        public void ShowDone(Did what, bool ok)
        {
            OnUi(() =>
            {
                if (ok && lblLog.Text != keptLog) { clearLog.Stop(); lblLog.Text = keptLog; }
                (what == Did.Paste ? btnPaste : what == Did.Send ? btnSend : btnLink).Flash(ok);
            });
        }

        // --- DowP ---

        /// <summary>saved: primero la ruta guardada; si no, solo donde lo deja el instalador.</summary>
        private static string FindDowP(bool saved)
        {
            var places = new List<string>();
            if (saved) places.Add(PanelConfig.Text("dowpPath"));
            try
            {
                using (var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\{ED4B4BD2-DCD4-4496-866F-94322AC0A7C8}_is1"))
                {
                    if (key?.GetValue("InstallLocation") is string location) places.Add(Path.Combine(location, "DowP.exe"));
                }
            }
            catch { }
            places.Add(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "DowP", "DowP.exe"));
            places.Add(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "DowP", "DowP.exe"));
            return places.Find(File.Exists);
        }

        /// <summary>Lo abre; si ya está abierto, lo trae delante.</summary>
        public bool LaunchDowP()
        {
            string target = FindDowP(true);
            if (target == null)
            {
                SetLog(Texts.T("Indica en Ajustes dónde está DowP."), Warn);
                return false;
            }
            try
            {
                System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(target) { WorkingDirectory = Path.GetDirectoryName(target), UseShellExecute = true });
                if (!IsConnected)
                {
                    launching = DateTime.Now.AddSeconds(30);
                    btnLink.Fill = Busy;
                }
                return true;
            }
            catch (Exception ex)
            {
                SetLog(Texts.T("No se pudo abrir DowP ({0}). Revisa su ruta en Ajustes.", ex.Message), Bad);
                return false;
            }
        }
    }

    /// <summary>Botón con icono, texto o ambos.</summary>
    internal class PanelButton : Button
    {
        private string iconName, label = "";
        private Color? filled;
        private bool on, over;
        private Color? flash;
        private Timer flashEnd;

        public bool Plain;
        public string IconName { get => iconName; set { iconName = value; Invalidate(); } }
        public string Label { get => label; set { label = value; Invalidate(); } }
        public Color? Fill { get => filled; set { filled = value; Invalidate(); } }
        public bool On { get => on; set { on = value; Invalidate(); } }

        public void Flash(bool ok)
        {
            flash = ok ? DowPDockableControl.Good : DowPDockableControl.Bad;
            if (flashEnd == null)
            {
                flashEnd = new Timer();
                flashEnd.Tick += (s, e) => { flashEnd.Stop(); flash = null; Invalidate(); };
            }
            flashEnd.Stop();
            flashEnd.Interval = ok ? 1200 : 3000;
            flashEnd.Start();
            Invalidate();
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing) flashEnd?.Dispose();
            base.Dispose(disposing);
        }

        public PanelButton()
        {
            Cursor = Cursors.Hand;
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
        }

        protected override void OnMouseEnter(EventArgs e) { over = true; base.OnMouseEnter(e); Invalidate(); }
        protected override void OnMouseLeave(EventArgs e) { over = false; base.OnMouseLeave(e); Invalidate(); }

        protected override void OnPaint(PaintEventArgs e)
        {
            float scale = DeviceDpi / 96f;
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.Clear(DowPDockableControl.Back);

            bool wide = label != "";
            Color fill = wide ? (over ? Color.FromArgb(90, 90, 90) : DowPDockableControl.Hover)
                : over ? DowPDockableControl.Hover : Plain ? DowPDockableControl.Back : DowPDockableControl.Raised;
            Color ink = flash ?? (on ? DowPDockableControl.Accent : wide ? DowPDockableControl.Text1 : DowPDockableControl.Text2);
            if (filled != null)
            {
                Color own = flash == DowPDockableControl.Bad ? DowPDockableControl.Bad : filled.Value;
                fill = over ? ControlPaint.Light(own, 0.25f) : own;
                ink = Color.White;
            }
            string icon = flash == DowPDockableControl.Good ? "check_circle" : iconName;
            if (!Enabled)
            {
                fill = Mix(fill);
                ink = Mix(ink);
            }

            using (GraphicsPath shape = Rounded(new RectangleF(0.5f, 0.5f, Width - 1.5f, Height - 1.5f), 6 * scale))
            {
                using (var brush = new SolidBrush(fill)) g.FillPath(brush, shape);
                if (!wide && !Plain && filled == null)
                    using (var pen = new Pen(on && Enabled ? DowPDockableControl.Accent : DowPDockableControl.Line)) g.DrawPath(pen, shape);
                if (Focused && ShowFocusCues)
                    using (var pen = new Pen(DowPDockableControl.Accent, 1.5f * scale)) g.DrawPath(pen, shape);
            }

            int size = iconName == null ? 0 : (int)(18 * scale), gap = size > 0 && wide ? (int)(6 * scale) : 0;
            int text = wide ? Math.Min(TextRenderer.MeasureText(label, Font, Size.Empty, TextFormatFlags.NoPadding).Width, Width - size - gap - (int)(8 * scale)) : 0;
            int x = (Width - size - gap - text) / 2;
            if (size > 0) SvgIcons.Draw(g, icon, ink, new Rectangle(x, (Height - size) / 2, size, size));
            if (wide)
                TextRenderer.DrawText(g, label, Font, new Rectangle(x + size + gap, 0, text + 2, Height), ink,
                    TextFormatFlags.NoPadding | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.SingleLine);
        }

        private static Color Mix(Color c)
        {
            Color b = DowPDockableControl.Back;
            return Color.FromArgb((c.R * 35 + b.R * 65) / 100, (c.G * 35 + b.G * 65) / 100, (c.B * 35 + b.B * 65) / 100);
        }

        private static GraphicsPath Rounded(RectangleF r, float d)
        {
            d = Math.Min(d * 2, Math.Min(r.Width, r.Height));
            var path = new GraphicsPath();
            path.AddArc(r.X, r.Y, d, d, 180, 90);
            path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
            path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }
    }
}
