using System;
using System.Drawing;
using System.IO;
using System.Net;
using System.Windows.Forms;

internal sealed class TransferWindow : Form
{
    private const string Endpoint = "http://10.0.2.4:8765";
    private const int Limit = 16 * 1024 * 1024;
    private readonly Label target = new Label();
    private string sessionKey;

    [STAThread]
    private static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new TransferWindow());
    }

    private TransferWindow()
    {
        Text = "Transfer to Linux";
        TopMost = true;
        ClientSize = new Size(360, 130);
        MinimumSize = new Size(280, 140);
        target.Dock = DockStyle.Fill;
        target.TextAlign = ContentAlignment.MiddleCenter;
        target.Padding = new Padding(12);
        target.AllowDrop = true;
        target.Text = "Drag an Explorer file here and keep holding.";
        target.DragEnter += OfferFile;
        Controls.Add(target);
        Shown += delegate {
            try { Connect(); }
            catch (Exception error) { target.Text = error.Message; }
        };
    }

    private void Connect()
    {
        DriveInfo tools = new DriveInfo(AppDomain.CurrentDomain.BaseDirectory);
        if (!tools.IsReady || tools.VolumeLabel != "DUALRUN")
        {
            tools = Array.Find(DriveInfo.GetDrives(), drive =>
                drive.DriveType == DriveType.Removable && drive.IsReady && drive.VolumeLabel == "DUALRUN");
        }
        if (tools == null)
            throw new IOException("Enable drag and drop in the Dual Run launcher and open this app in that Windows session.");
        sessionKey = File.ReadAllText(Path.Combine(tools.RootDirectory.FullName, "key.txt")).Trim();
        using (HttpWebResponse response = Send("/ready", null)) { }
        target.Text = "Drag one file here. Keep holding until the Linux file icon appears.";
    }

    private HttpWebResponse Send(string path, Stream file)
    {
        HttpWebRequest request = (HttpWebRequest)WebRequest.Create(Endpoint + path);
        request.Proxy = null;
        request.AllowAutoRedirect = false;
        request.Timeout = 8000;
        request.ReadWriteTimeout = 8000;
        request.Headers["X-Dual-Run"] = sessionKey;
        if (file != null)
        {
            request.Method = "PUT";
            request.ContentLength = file.Length;
            request.ServicePoint.Expect100Continue = false;
            using (Stream output = request.GetRequestStream()) { file.CopyTo(output); }
        }
        return (HttpWebResponse)request.GetResponse();
    }

    private void OfferFile(object sender, DragEventArgs e)
    {
        e.Effect = DragDropEffects.None;
        if ((e.KeyState & 1) == 0) return;
        try
        {
            string[] paths = e.Data.GetData(DataFormats.FileDrop) as string[];
            if (paths == null || paths.Length != 1 || !File.Exists(paths[0]))
            {
                target.Text = "Drag one regular file from Explorer.";
                return;
            }
            using (FileStream file = File.OpenRead(paths[0]))
            {
                if (file.Length > Limit)
                {
                    target.Text = "Choose a file of 16 MiB or smaller.";
                    return;
                }
                if (sessionKey == null) Connect();
                string gesture;
                using (HttpWebResponse response = Send("/gesture", null))
                using (StreamReader reader = new StreamReader(response.GetResponseStream()))
                    gesture = reader.ReadToEnd();
                Guid id;
                if (!Guid.TryParseExact(gesture, "D", out id))
                    throw new IOException("Release the mouse and start the drag again.");
                target.Text = "Preparing the file. Keep holding the mouse button.";
                target.Refresh();
                string name = Uri.EscapeDataString(Path.GetFileName(paths[0]));
                using (HttpWebResponse response = Send("/offer/" + id + "/" + name, file)) { }
            }
            target.Text = "Continue into a Linux folder and release to copy.";
        }
        catch (Exception error)
        {
            sessionKey = null;
            target.Text = "Release the mouse and try again.\n" + error.Message;
        }
    }
}
