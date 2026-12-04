// The Builder's Python side (service.py), started as a process of its own and spoken to over its stdin and stdout, one JSON object a line.
// It holds what the window shows (Props, kept up to date by its "set" lines) and does what the buttons ask (Call). A file, folder or text it
// needs is asked of this window ("ask"), which shows its own dialog and answers.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Threading;

namespace BuilderWindow
{
    public class Bridge
    {
        public readonly Dictionary<string, object> Props = new Dictionary<string, object>();
        public event Action<ICollection<string>> Changed;  // names of the properties that changed, on the window's thread
        public event Action<string, object[]> Signal;
        public event Action<string> Died;
        public Func<Dictionary<string, object>, object> Ask;  // a dialog's answer, asked on the window's thread
        public bool Ready;

        readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = int.MaxValue, RecursionLimit = 256 };
        readonly Dispatcher ui;
        readonly Dictionary<int, Action<object>> waiting = new Dictionary<int, Action<object>>();
        Process proc;
        StreamWriter input;
        int nextId;
        public string Engine, StartError;
        readonly StringBuilder errors = new StringBuilder();

        public Bridge(Dispatcher ui) { this.ui = ui; }

        // ---- where the Python side is: beside this exe (the release), or the source (a development copy), or a built app in builder\dist
        public static string[] FindEngine()
        {
            var here = AppDomain.CurrentDomain.BaseDirectory;
            var beside = Path.Combine(here, "3DS2U.exe");
            if (File.Exists(beside)) return new[] { beside, "--service" };
            foreach (var up in new[] { Path.Combine(here, ".."), Path.Combine(here, "..", "builder"), Path.Combine(here, "..", "..", "builder") })
            {
                var app = Path.GetFullPath(Path.Combine(up, "app.py"));
                if (File.Exists(app)) return new[] { "python", "\"" + app + "\" --service" };
            }
            return null;
        }

        public bool Start()
        {
            var engine = FindEngine();
            if (engine == null) { StartError = "The Builder's engine wasn't found: put this window beside 3DS2U.exe."; return false; }
            Engine = engine[0];
            var info = new ProcessStartInfo(engine[0], engine[1])
            {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8,
                WorkingDirectory = Path.GetDirectoryName(Path.GetFullPath(engine[0] == "python" ? engine[1].Split('"')[1] : engine[0]))
            };
            info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            info.EnvironmentVariables["PYTHONUTF8"] = "1";
            try
            {
                proc = Process.Start(info);
            }
            catch (Exception e) { StartError = "The Builder's engine didn't start: " + e.Message; return false; }
            input = new StreamWriter(proc.StandardInput.BaseStream, new UTF8Encoding(false)) { AutoFlush = true, NewLine = "\n" };
            new Thread(ReadOut) { IsBackground = true, Name = "engine out" }.Start();
            new Thread(ReadErr) { IsBackground = true, Name = "engine err" }.Start();
            return true;
        }

        void ReadErr()
        {
            string line;
            while ((line = proc.StandardError.ReadLine()) != null)
            {
                lock (errors) { errors.AppendLine(line); if (errors.Length > 20000) errors.Remove(0, errors.Length - 20000); }
                Program.Log("engine: " + line);
            }
        }

        public string ErrorTail() { lock (errors) return errors.ToString(); }

        void ReadOut()
        {
            string line;
            while ((line = proc.StandardOutput.ReadLine()) != null)
            {
                Dictionary<string, object> msg;
                try { msg = json.DeserializeObject(line) as Dictionary<string, object>; }
                catch (Exception) { continue; }
                if (msg == null) continue;
                var m = msg;
                ui.BeginInvoke(new Action(() => Handle(m)));
            }
            ui.BeginInvoke(new Action(() => { if (Died != null) Died(ErrorTail()); }));
        }

        void Handle(Dictionary<string, object> msg)
        {
            var t = msg.ContainsKey("t") ? msg["t"] as string : "";
            if (t == "props" || t == "set")
            {
                var v = msg["v"] as Dictionary<string, object>;
                if (v == null) return;
                foreach (var kv in v) Props[kv.Key] = kv.Value;
                if (t == "props") Ready = true;
                if (Changed != null) Changed(v.Keys);
            }
            else if (t == "ret")
            {
                int id = Convert.ToInt32(msg["id"]);
                Action<object> then;
                if (waiting.TryGetValue(id, out then))
                {
                    waiting.Remove(id);
                    if (msg.ContainsKey("error")) Program.Log("call failed: " + msg["error"]);
                    else if (then != null) then(msg.ContainsKey("v") ? msg["v"] : null);
                }
            }
            else if (t == "signal")
            {
                if (Signal != null) Signal(msg["name"] as string, msg.ContainsKey("args") ? msg["args"] as object[] : new object[0]);
            }
            else if (t == "ask")
            {
                object answer = null;
                try { answer = Ask != null ? Ask(msg) : null; }
                catch (Exception e) { Program.Log("ask failed: " + e); }
                Send(new Dictionary<string, object> { { "t", "answer" }, { "id", msg["id"] }, { "v", answer } });
            }
        }

        void Send(Dictionary<string, object> msg)
        {
            if (input == null) return;
            try { input.WriteLine(json.Serialize(msg)); }
            catch (IOException) { }
            catch (ObjectDisposedException) { }
        }

        public void Call(string name, params object[] args) { CallThen(name, null, args); }

        public void CallThen(string name, Action<object> then, params object[] args)
        {
            int id = ++nextId;
            waiting[id] = then;
            Send(new Dictionary<string, object> { { "t", "call" }, { "id", id }, { "name", name }, { "args", args } });
        }

        public void Shown() { Send(new Dictionary<string, object> { { "t", "shown" } }); }

        public void Quit()
        {
            Send(new Dictionary<string, object> { { "t", "quit" } });
            try
            {
                if (proc != null && !proc.WaitForExit(4000)) proc.Kill();
            }
            catch (Exception) { }
        }

        // ---- reading what the properties hold
        public object Get(string name) { object v; return Props.TryGetValue(name, out v) ? v : null; }
        public string S(string name) { return Conv.Str(Get(name)); }
        public bool B(string name) { return Conv.Bool(Get(name)); }
        public double D(string name) { return Conv.Num(Get(name)); }
        public object[] L(string name) { return Conv.List(Get(name)); }
        public Dictionary<string, object> M(string name) { return Get(name) as Dictionary<string, object>; }
    }

    public static class Conv
    {
        public static string Str(object v) { return v == null ? "" : v is string ? (string)v : Convert.ToString(v, System.Globalization.CultureInfo.InvariantCulture); }
        public static bool Bool(object v)
        {
            if (v == null) return false;
            if (v is bool) return (bool)v;
            if (v is string) return ((string)v).Length > 0;
            if (v is object[]) return ((object[])v).Length > 0;
            try { return Convert.ToDouble(v) != 0; } catch (Exception) { return true; }
        }
        public static double Num(object v)
        {
            if (v == null || v is string) { double d; return v != null && double.TryParse((string)v, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out d) ? d : 0; }
            try { return Convert.ToDouble(v); } catch (Exception) { return 0; }
        }
        public static object[] List(object v)
        {
            if (v is object[]) return (object[])v;
            var al = v as System.Collections.ArrayList;
            return al != null ? al.ToArray() : new object[0];
        }
        public static object Field(object row, string key)
        {
            var d = row as Dictionary<string, object>;
            object v;
            return d != null && d.TryGetValue(key, out v) ? v : null;
        }
        public static string F(object row, string key) { return Str(Field(row, key)); }
        public static bool FB(object row, string key) { return Bool(Field(row, key)); }
    }
}
