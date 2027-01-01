const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {execFileSync} = require('node:child_process');

test('native tray history parses real JSON collections and copies complete cached captures', {skip: process.platform !== 'win32'}, () => {
  const tempRoot = fs.realpathSync(os.tmpdir());
  const folder = fs.mkdtempSync(path.join(tempRoot, 'pinelink-tray-history-'));
  try {
    const framework = path.join(process.env.WINDIR, 'Microsoft.NET', 'Framework64', 'v4.0.30319');
    const sourcePath = path.join(folder, 'PineLinkTray.cs');
    const harness = path.join(folder, 'TrayHistoryHarness.cs');
    const exe = path.join(folder, 'TrayHistoryHarness.exe');
    const screenshot = path.join(__dirname, '../runtime/pinelink-tray-history.png');
    fs.mkdirSync(path.dirname(screenshot), {recursive:true});
    let source = fs.readFileSync(path.join(__dirname, '../pinelink/windows/PineLinkTray.cs'), 'utf8');
    // Exercise the production UI and parser without touching the user's clipboard,
    // live API, tray, or preferences. Only these two external boundaries are replaced.
    const clipboardCall = 'Clipboard.SetDataObject(data, true, 10, 20);';
    assert.equal(source.split(clipboardCall).length, 2);
    source = source.replace(clipboardCall, 'TrayHistoryHarness.Copy(data);');
    const requestStart = /private static Dictionary<string, object> Request\(string method, string path, object body, int timeoutMs, bool includeFailure = false\)\s*\{/;
    assert.match(source, requestStart);
    source = source.replace(requestStart, '$&\n            if (TrayHistoryHarness.Enabled) return TrayHistoryHarness.Request(method, path, body);');
    fs.writeFileSync(sourcePath, source);
    fs.writeFileSync(harness, String.raw`
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.Reflection;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
namespace PineLinkTrayApp {
  internal static class TrayHistoryHarness {
    public static bool Enabled = true;
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static readonly ManualResetEvent OldStarted = new ManualResetEvent(false);
    static readonly ManualResetEvent ReleaseOld = new ManualResetEvent(false);
    static readonly ManualResetEvent OldFinished = new ManualResetEvent(false);
    static volatile bool SlowOld, Offline, FailCopy;
    static int Copies, Inserts, ApiCopies, Gets;
    static string Copied;
    static readonly string FullText = "First line\r\nSecond line with Unicode: \u2603 \u00e9\r\n\r\n" + new string('x', 700) + " END";
    static Dictionary<string, object> Entry(string id, string title, string text, bool ready) {
      return new Dictionary<string, object> {
        {"id",id},{"title",title},{"text",text},{"source","quick_clipboard"},
        {"transcript_ready",ready},{"audio_available",false},{"saved_at",1798820000}
      };
    }
    static Dictionary<string, object> Reply(string title, int count) {
      var rows = new List<object>();
      for (int i=0;i<count;i++) rows.Add(Entry("capture:fixture"+i, i==0?title:"Synthetic capture "+i, i==0?FullText:"Synthetic saved words "+i, i!=2));
      return PineApi.ParseJson(Json.Serialize(new Dictionary<string, object>{{"items",rows},{"total",812}}));
    }
    public static Dictionary<string, object> Request(string method, string route, object body) {
      if (route=="/tags") return PineApi.ParseJson("{\"tags\":[\"Garden\",\"Project\"]}");
      if (method=="GET" && route.StartsWith("/history?")) {
        Interlocked.Increment(ref Gets);
        if (Offline) return null;
        if (SlowOld && route.EndsWith("q=old")) {
          OldStarted.Set();
          if (!ReleaseOld.WaitOne(5000)) throw new Exception("old search did not release");
          OldFinished.Set();
          return Reply("Old response must not replace current results",1);
        }
        return Reply(route.EndsWith("q=new")?"New search response":"Synthetic capture with full text",30);
      }
      if (route.EndsWith("/insert")) Interlocked.Increment(ref Inserts);
      else if (route.EndsWith("/copy")) Interlocked.Increment(ref ApiCopies);
      else throw new Exception("Unexpected synthetic API route: "+route);
      return new Dictionary<string, object>{{"ok",true}};
    }
    public static void Copy(DataObject data) {
      Check(Thread.CurrentThread.GetApartmentState()==ApartmentState.STA,"copy must be synchronous on STA");
      if (FailCopy) throw new System.Runtime.InteropServices.ExternalException("synthetic clipboard busy");
      Copied=data.GetText(TextDataFormat.UnicodeText);
      Copies++;
    }
    static void Check(bool value, string message) { if(!value) throw new Exception(message); }
    static T Field<T>(object obj,string name) { return (T)obj.GetType().GetField(name,BindingFlags.Instance|BindingFlags.NonPublic).GetValue(obj); }
    static void Click(Control control) { typeof(Control).GetMethod("OnClick",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(control,new object[]{EventArgs.Empty}); }
    static void Pump(int milliseconds) {
      var until=DateTime.UtcNow.AddMilliseconds(milliseconds);
      do { Application.DoEvents(); Thread.Sleep(5); } while(DateTime.UtcNow<until);
    }
    static void Wait(Func<bool> ready,string message) {
      var until=DateTime.UtcNow.AddSeconds(6);
      while(!ready() && DateTime.UtcNow<until) Pump(10);
      Check(ready(),message);
    }
    static void Render(PineLinkHistoryForm form,List<Dictionary<string,object>> rows,int total,bool ok) {
      typeof(PineLinkHistoryForm).GetMethod("RenderItems",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(form,new object[]{rows,total,ok});
    }
    [STAThread] static void Main(string[] args) {
      Application.EnableVisualStyles();
      Application.SetCompatibleTextRenderingDefault(false);
      var payload=Reply("Synthetic capture with full text",30);
      Check(payload["items"] is System.Collections.ArrayList,"fixture must reproduce real nested ArrayList");
      Check(!(payload["items"] is object[]),"old cast must fail on this real serializer shape");
      Check(PineApi.Items(payload,"items").Count==30,"JSON capture list was discarded");
      Check(PineApi.Items(PineApi.ParseJson("{\"items\":\"wrong shape\"}"),"items").Count==0,"scalar must not become array");
      Check(PineApi.Items(new Dictionary<string,object>{{"items",new object[]{1,2}}},"items").Count==2,"object arrays still supported");
      Check(PineApi.StrList(PineApi.ParseJson("{\"tags\":[\" Garden \",\"Project\"]}"),"tags")[0]=="Garden","tag arrays must parse");
      int notifications=0;
      using(var form=new PineLinkHistoryForm(null, message=>notifications++,null,null)) {
        IntPtr handle=form.Handle;
        form.RefreshFromApiAsync(false);
        var list=Field<FlowLayoutPanel>(form,"_listPanel");
        var status=Field<Label>(form,"_statusLabel");
        var search=Field<TextBox>(form,"_searchBox");
        var timer=Field<System.Windows.Forms.Timer>(form,"_debounce");
        Wait(()=>list.Controls.Count==30,"refresh did not render all 30 saved captures");
        Check(status.Text.Contains("30 of 812"),"total/list count mismatch");
        Check(Field<List<string>>(form,"_savedTags").Count==2,"saved tags absent");
        // DrawToBitmap skips hidden child controls. Realize only this synthetic
        // fixture offscreen, fully transparent and without activation.
        form.Location=new Point(-10000,-10000);
        form.Opacity=0;
        form.Show();
        form.PerformLayout();
        Application.DoEvents();
        using(var bitmap=new Bitmap(form.Width,form.Height)) {
          form.DrawToBitmap(bitmap,new Rectangle(Point.Empty,form.Size));
          bitmap.Save(args[0],ImageFormat.Png);
        }
        form.Hide();
        Control card=list.Controls[0];
        int calls=Gets;
        Click(card);
        Check(Copies==1 && Copied==FullText,"card must synchronously copy full unmodified text");
        int targets=1;
        foreach(Control child in card.Controls) {
          if (child.Name=="historyInsert") continue;
          if (child is Label || child.AccessibleName=="Copy complete transcript") {
            Click(child); targets++;
            Check(Copies==targets && Copied==FullText,"title/body/meta/copy control routed incorrectly");
          }
        }
        Check(targets==6 && notifications==6,"all card text/copy routes required");
        foreach(Control child in card.Controls) Check(child.Right<=card.ClientSize.Width,"card action clipped after scrollbar appeared");
        Check(Gets==calls && ApiCopies==0 && Inserts==0,"copy must not refetch, insert, or queue late API overwrite");
        Click(list.Controls[2]);
        Check(Copies==targets,"pending capture must not copy");
        FailCopy=true;
        Click(card);
        Check(status.Text.StartsWith("Could not copy") && Copies==targets,"clipboard failure reported success");
        FailCopy=false;
        Click(card.Controls["historyInsert"]);
        Wait(()=>Inserts==1,"explicit insertion action missing");
        Check(Copies==targets && ApiCopies==0,"successful insert changed primary copy flow");
        Offline=true;
        form.RefreshFromApiAsync(false);
        Wait(()=>status.Text.StartsWith("Offline"),"offline state missing");
        Check(list.Controls.Count==30 && object.ReferenceEquals(card,list.Controls[0]),"transient outage discarded cached captures");
        Offline=false;
        search.Text="old";timer.Stop();SlowOld=true;
        form.RefreshFromApiAsync(false);
        Wait(()=>OldStarted.WaitOne(0),"old request did not start");
        search.Text="new";timer.Stop();
        form.RefreshFromApiAsync(false);
        Wait(()=>Field<List<Dictionary<string,object>>>(form,"_cachedItems")[0]["title"].ToString()=="New search response","new request did not render");
        ReleaseOld.Set();
        Wait(()=>OldFinished.WaitOne(0),"old request did not finish");
        Pump(200);
        Check(Field<List<Dictionary<string,object>>>(form,"_cachedItems")[0]["title"].ToString()=="New search response","stale search replaced current list");
        Render(form,new List<Dictionary<string,object>>(),0,true);
        Check(list.Controls.Count==1 && list.Controls[0].Name=="historyEmpty" && list.Controls[0].Text.Contains("match"),"filtered empty state is blank");
        search.Text="";timer.Stop();
        Render(form,new List<Dictionary<string,object>>(),0,true);
        Check(list.Controls[0].Text.Contains("No saved captures"),"empty library state is blank");
        timer.Dispose();
      }
      Console.WriteLine("history passed: real ArrayList parser; 30 of 812 rendered; tags; full cached copy on 6 UI targets; unclipped controls; clipboard error; pending capture; explicit insert; offline cache; stale search; empty states; clipboard-neutral screenshot");
    }
  }
}
`);
    execFileSync(path.join(framework, 'csc.exe'), [
      '/nologo','/target:exe','/main:PineLinkTrayApp.TrayHistoryHarness',`/out:${exe}`,
      ...['System.Windows.Forms.dll','System.Drawing.dll','System.Web.Extensions.dll'].map(n=>`/reference:${path.join(framework,n)}`),
      sourcePath,harness,
    ], {encoding:'utf8'});
    const output=execFileSync(exe,[screenshot],{encoding:'utf8',timeout:30000});
    assert.match(output,/history passed:/);
    process.stdout.write(output);
  } finally {
    const resolved = fs.realpathSync(folder);
    assert.equal(path.dirname(resolved).toLowerCase(), tempRoot.toLowerCase());
    assert.ok(path.basename(resolved).startsWith('pinelink-tray-history-'));
    fs.rmSync(folder,{recursive:true,force:true});
  }
});
