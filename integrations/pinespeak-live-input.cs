using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Web.Script.Serialization;
using System.Windows.Automation;
using System.Windows.Forms;

public static class PineSpeakLiveInput {
    [StructLayout(LayoutKind.Sequential)] struct INPUT { public uint type; public InputUnion data; }
    [StructLayout(LayoutKind.Explicit)] struct InputUnion {
        [FieldOffset(0)] public KEYBDINPUT keyboard;
        [FieldOffset(0)] public MOUSEINPUT mouse;
        [FieldOffset(0)] public HARDWAREINPUT hardware;
    }
    [StructLayout(LayoutKind.Sequential)] struct KEYBDINPUT {
        public ushort vk, scan; public uint flags, time; public UIntPtr extra;
    }
    [StructLayout(LayoutKind.Sequential)] struct MOUSEINPUT {
        public int x, y; public uint mouseData, flags, time; public UIntPtr extra;
    }
    [StructLayout(LayoutKind.Sequential)] struct HARDWAREINPUT {
        public uint message; public ushort low, high;
    }
    [StructLayout(LayoutKind.Sequential)] struct RECT { public int left, top, right, bottom; }
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr hWnd, System.Text.StringBuilder text, int count);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);

    static string WindowTitle(IntPtr hWnd) {
        if (hWnd==IntPtr.Zero) return "";
        try {
            var sb=new System.Text.StringBuilder(160);
            int n=GetWindowText(hWnd, sb, sb.Capacity);
            return n>0 ? sb.ToString().Trim() : "";
        } catch { return ""; }
    }
    [DllImport("user32.dll")] static extern uint GetClipboardSequenceNumber();
    [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll", SetLastError=true)] static extern uint SendInput(uint count, INPUT[] inputs, int size);

    static object No(string reason, string code="focus_unavailable") {
        return new {ok=false, editable=false, reason=reason, code=code};
    }
    static string BaseDecision(bool focused, bool focusable, bool enabled, bool offscreen,
                               bool password, bool modifiers) {
        if (modifiers) return "modifier_held";
        if (password) return "password_field";
        if (!focused) return "not_focused";
        if (!enabled) return "disabled_field";
        if (offscreen) return "offscreen_field";
        if (!focusable) return "not_keyboard_focusable";
        return "";
    }
    // Pure decision logic: an accessibility provider must positively report
    // writability. Unsupported/mixed attributes are never treated as false.
    static string Decision(bool conventional, bool focused, bool focusable, bool enabled,
                           bool offscreen, bool password, bool modifiers,
                           bool valuePresent, int valueReadOnly, bool textPresent, int textReadOnly) {
        string blocked=BaseDecision(focused,focusable,enabled,offscreen,password,modifiers);
        if (blocked!="") return blocked;
        if ((valuePresent && valueReadOnly==1) || (textPresent && textReadOnly==1))
            return "readonly_field";
        if (conventional && valuePresent && valueReadOnly==0) return "";
        // Firefox generic contenteditable roots can expose a writable TextPattern
        // while their control type is Group/Custom rather than Edit/Document.
        if (textPresent && textReadOnly==0) return "";
        if (textPresent) return "text_editability_unknown";
        if (!conventional) return "unsupported_text_control";
        return "writable_pattern_unavailable";
    }
    static int ReadOnlyValue(object value) { return value is bool ? ((bool)value ? 1 : 0) : -1; }
    static string Reason(string code) {
        switch(code) {
            case "modifier_held": return "Release modifier keys before dictating.";
            case "password_field": return "Live link does not type into password fields.";
            case "not_focused": return "Click inside the text field so it has keyboard focus.";
            case "disabled_field": return "The focused text field is disabled.";
            case "offscreen_field": return "The focused text field is outside the visible area.";
            case "not_keyboard_focusable": return "The focused control is not a keyboard text field.";
            case "readonly_field": return "The focused field reports that it is read-only.";
            case "text_editability_unknown": return "The application has not confirmed this text field is writable.";
            case "unsupported_text_control": return "The focused control does not expose an editable text pattern.";
            case "writable_pattern_unavailable": return "The application does not expose a writable text pattern for this field.";
            case "no_foreground_window": return "Focus an application with an editable text field.";
            case "no_focused_element": return "Windows could not identify the focused text field.";
            default: return "The focused application does not expose a writable text field.";
        }
    }
    static string Key(AutomationElement element, IntPtr window) {
        return window.ToInt64().ToString() + ":" + String.Join(".", element.GetRuntimeId());
    }
    static bool Modifiers() {
        foreach (int key in new int[] {0x10,0x11,0x12,0x5B,0x5C})
            if ((GetAsyncKeyState(key) & 0x8000) != 0) return true;
        return false;
    }
    static AutomationElement Focus(out IntPtr window, out string reason, out string code) {
        window=GetForegroundWindow(); code=""; reason="";
        if (window==IntPtr.Zero) code="no_foreground_window";
        else if (Modifiers()) code="modifier_held";
        if (code!="") { reason=Reason(code); return null; }
        AutomationElement element=AutomationElement.FocusedElement;
        if (element==null) { code="no_focused_element"; reason=Reason(code); return null; }
        var current=element.Current;
        code=BaseDecision(current.HasKeyboardFocus,current.IsKeyboardFocusable,current.IsEnabled,
                          current.IsOffscreen,current.IsPassword,false);
        if (code!="") { reason=Reason(code); return null; }
        bool conventional=current.ControlType==ControlType.Edit || current.ControlType==ControlType.Document;
        bool valuePresent=false, textPresent=false; int valueReadOnly=-1, textReadOnly=-1;
        object pattern;
        if (element.TryGetCurrentPattern(ValuePattern.Pattern,out pattern)) {
            valuePresent=true; valueReadOnly=((ValuePattern)pattern).Current.IsReadOnly ? 1 : 0;
        }
        if (element.TryGetCurrentPattern(TextPattern.Pattern,out pattern)) {
            textPresent=true;
            textReadOnly=ReadOnlyValue(((TextPattern)pattern).DocumentRange.GetAttributeValue(TextPattern.IsReadOnlyAttribute));
        }
        code=Decision(conventional,current.HasKeyboardFocus,current.IsKeyboardFocusable,current.IsEnabled,
                      current.IsOffscreen,current.IsPassword,false,valuePresent,valueReadOnly,textPresent,textReadOnly);
        if (code!="") { reason=Reason(code); return null; }
        return element;
    }
    const int PasteLimit=2000000;
    public sealed class PasteResult {
        public bool ok, editable=true, partial, copied;
        public string code, reason;
        public uint inputs_sent;
        public int requested_chars;
    }
    static PasteResult PasteOutcome(string code, int length, bool copied=false, uint sent=0) {
        string reason=code=="" ? "Paste shortcut sent." : code=="clipboard_changed" ?
            "The clipboard changed before pasting. Nothing was retried." : code=="clipboard_unavailable" ?
            "The clipboard was unavailable. Nothing was pasted." : code=="focus_changed" ?
            "The text field changed. Nothing was pasted." : code=="partial_paste" ?
            "Windows did not accept the complete paste shortcut. It was not retried." :
            "Paste could not be confirmed. Check the text field before trying again.";
        return new PasteResult {ok=code=="",code=code,reason=reason,copied=copied,
            partial=sent>0 && sent<4,inputs_sent=sent,requested_chars=length};
    }
    static bool PasteText(string text) {
        if(String.IsNullOrWhiteSpace(text)||text.Length>PasteLimit)return false;
        foreach(char c in text)if(Char.IsControl(c)&&c!='\r'&&c!='\n'&&c!='\t')return false;
        return true;
    }
    // Pure policy used by the real adapter and selftests. Each explicit request
    // copies once and dispatches at most one shortcut; no text/key replay.
    static PasteResult PasteFlow(string text, Func<string> focus, Action<string> copy,
                                 Func<string,bool> verify, Func<bool> unchanged,
                                 Func<uint> send, Action<uint> cleanup) {
        int length=text==null?0:text.Length;
        if(!PasteText(text))return PasteOutcome("invalid_text",length);
        string blocked=focus();
        if(blocked!="")return PasteOutcome(blocked,length);
        try { copy(text); }
        catch { return PasteOutcome("clipboard_unavailable",length); }
        try {
            if(!verify(text))return PasteOutcome("clipboard_changed",length);
            blocked=focus();
            if(blocked!="")return PasteOutcome(blocked,length,unchanged());
            if(!unchanged())return PasteOutcome("clipboard_changed",length);
        } catch { return PasteOutcome("clipboard_unavailable",length); }
        uint sent;
        try { sent=send(); }
        catch { return PasteOutcome("paste_unconfirmed",length,false); }
        if(sent!=4) {
            // Only release keys known to have been pressed. Never press V again.
            if(sent>0 && sent<4)try { cleanup(sent); } catch {}
            bool copied=false;try { copied=unchanged(); } catch {}
            return PasteOutcome("partial_paste",length,copied,sent);
        }
        return PasteOutcome("",length,true,sent);
    }
    static INPUT KeyInput(ushort key, bool up) {
        INPUT input=new INPUT();input.type=1;input.data.keyboard.vk=key;input.data.keyboard.flags=up?2u:0u;return input;
    }
    static string PasteFocus(out IntPtr window, out string target, out double x, out double y, out string reason, out string code) {
        window=GetForegroundWindow(); target=""; x=0; y=0; reason=""; code="";
        if (window==IntPtr.Zero) { code="no_foreground_window"; reason=Reason(code); return code; }
        if (Modifiers()) { code="modifier_held"; reason=Reason(code); return code; }
        RECT bounds;
        if (GetWindowRect(window,out bounds)) {
            x=(bounds.left+bounds.right)/2.0; y=(bounds.top+bounds.bottom)/2.0;
        }
        target="hwnd:"+window.ToInt64().ToString();
        return "";
    }
    static object Paste(string expected, string text) {
        uint sequence=0;
        bool windowTarget=expected!=null && expected.StartsWith("hwnd:");
        Func<string> validate=()=>{
            try {
                if (windowTarget) {
                    IntPtr window;string target,reason,code;double x,y;
                    string blocked=PasteFocus(out window,out target,out x,out y,out reason,out code);
                    if(blocked!="")return blocked;
                    return target==expected?"":"focus_changed";
                }
                IntPtr win;string r,c;AutomationElement element=Focus(out win,out r,out c);
                if(element==null)return c;
                return Key(element,win)==expected?"":"focus_changed";
            } catch { return "accessibility_provider_error"; }
        };
        return PasteFlow(text,validate,value=>{
            Clipboard.SetText(value,TextDataFormat.UnicodeText);sequence=GetClipboardSequenceNumber();
        },value=>{
            string actual=Clipboard.GetText(TextDataFormat.UnicodeText);
            return actual==value;
        },()=>Clipboard.ContainsText(TextDataFormat.UnicodeText)&&Clipboard.GetText(TextDataFormat.UnicodeText)==text,()=>{
            INPUT[] inputs=new INPUT[] {KeyInput(0x11,false),KeyInput(0x56,false),KeyInput(0x56,true),KeyInput(0x11,true)};
            return SendInput((uint)inputs.Length,inputs,Marshal.SizeOf(typeof(INPUT)));
        },sent=>{
            var release=new List<INPUT>();
            if(sent==2)release.Add(KeyInput(0x56,true));
            release.Add(KeyInput(0x11,true));
            INPUT[] inputs=release.ToArray();SendInput((uint)inputs.Length,inputs,Marshal.SizeOf(typeof(INPUT)));
        });
    }
    static Dictionary<string,bool> PasteTests() {
        var result=new Dictionary<string,bool>();
        int writes=0,sends=0,checks=0;string written="";
        string full=new string('x',12000)+"\r\nFull final line\tend. \u00e9 \u4f60\u597d \ud83d\ude00";
        var success=PasteFlow(full,()=>"",value=>{writes++;written=value;},value=>value==written,()=>true,()=>{sends++;return 4;},sent=>{});
        result["full_multiline_once"]=success.ok&&success.copied&&writes==1&&sends==1&&written==full&&success.requested_chars==full.Length;
        writes=0;sends=0;
        var blocked=PasteFlow("words",()=>"focus_changed",value=>writes++,value=>true,()=>true,()=>{sends++;return 4;},sent=>{});
        result["initial_focus_prevents_copy"]=!blocked.ok&&!blocked.copied&&writes==0&&sends==0;
        checks=0;writes=0;sends=0;
        blocked=PasteFlow("words",()=>++checks==1?"":"focus_changed",value=>writes++,value=>true,()=>true,()=>{sends++;return 4;},sent=>{});
        result["changed_focus_prevents_paste"]=blocked.code=="focus_changed"&&blocked.copied&&writes==1&&sends==0;
        sends=0;blocked=PasteFlow("words",()=>"",value=>{},value=>false,()=>true,()=>{sends++;return 4;},sent=>{});
        result["content_changed_prevents_paste"]=blocked.code=="clipboard_changed"&&!blocked.copied&&sends==0;
        blocked=PasteFlow("words",()=>"",value=>{},value=>true,()=>false,()=>{sends++;return 4;},sent=>{});
        result["sequence_changed_prevents_paste"]=blocked.code=="clipboard_changed"&&!blocked.copied&&sends==0;
        blocked=PasteFlow("words",()=>"",value=>{throw new Exception();},value=>true,()=>true,()=>{sends++;return 4;},sent=>{});
        result["clipboard_busy_prevents_paste"]=blocked.code=="clipboard_unavailable"&&!blocked.copied&&sends==0;
        for(uint count=0;count<4;count++) {
            uint observed=count,cleaned=99;sends=0;
            blocked=PasteFlow("words",()=>"",value=>{},value=>true,()=>true,()=>{sends++;return observed;},sent=>cleaned=sent);
            result["partial_no_replay_"+count]=!blocked.ok&&blocked.inputs_sent==count&&sends==1&&
                (count==0?cleaned==99:cleaned==count)&&blocked.partial==(count>0);
        }
        result["invalid_controls_rejected"]=!PasteText("a\0b")&&!PasteText("a\u001bb")&&PasteText("a\r\nb\tc");
        result["full_text_bound"]=PasteText(new string('x',PasteLimit))&&!PasteText(new string('x',PasteLimit+1));
        INPUT control=KeyInput(0x11,false),letter=KeyInput(0x56,false),letterUp=KeyInput(0x56,true),controlUp=KeyInput(0x11,true);
        result["one_ctrl_v_no_enter"]=control.data.keyboard.vk==0x11&&control.data.keyboard.flags==0&&letter.data.keyboard.vk==0x56&&
            letter.data.keyboard.flags==0&&letterUp.data.keyboard.vk==0x56&&letterUp.data.keyboard.flags==2&&controlUp.data.keyboard.vk==0x11&&controlUp.data.keyboard.flags==2;
        return result;
    }
    static object SelfTest() {
        var matrix=new Dictionary<string,bool>();
        matrix["edit_value"]=Decision(true,true,true,true,false,false,false,true,0,false,-1)=="";
        matrix["document_text"]=Decision(true,true,true,true,false,false,false,false,-1,true,0)=="";
        matrix["generic_contenteditable"]=Decision(false,true,true,true,false,false,false,false,-1,true,0)=="";
        matrix["generic_value_is_insufficient"]=Decision(false,true,true,true,false,false,false,true,0,false,-1)=="unsupported_text_control";
        matrix["readonly_value_veto"]=Decision(true,true,true,true,false,false,false,true,1,true,0)=="readonly_field";
        matrix["readonly_text_veto"]=Decision(true,true,true,true,false,false,false,true,0,true,1)=="readonly_field";
        matrix["mixed_attribute_rejected"]=ReadOnlyValue(TextPattern.MixedAttributeValue)==-1 &&
            Decision(false,true,true,true,false,false,false,false,-1,true,ReadOnlyValue(TextPattern.MixedAttributeValue))=="text_editability_unknown";
        matrix["unsupported_attribute_rejected"]=ReadOnlyValue(AutomationElement.NotSupported)==-1 &&
            Decision(false,true,true,true,false,false,false,false,-1,true,ReadOnlyValue(AutomationElement.NotSupported))=="text_editability_unknown";
        matrix["password_rejected"]=Decision(true,true,true,true,false,true,false,true,0,true,0)=="password_field";
        matrix["unfocused_rejected"]=Decision(false,false,true,true,false,false,false,false,-1,true,0)=="not_focused";
        matrix["nonfocusable_rejected"]=Decision(false,true,false,true,false,false,false,false,-1,true,0)=="not_keyboard_focusable";
        matrix["disabled_rejected"]=Decision(false,true,true,false,false,false,false,false,-1,true,0)=="disabled_field";
        matrix["offscreen_rejected"]=Decision(false,true,true,true,true,false,false,false,-1,true,0)=="offscreen_field";
        matrix["modifiers_rejected"]=Decision(false,true,true,true,false,false,true,false,-1,true,0)=="modifier_held";
        matrix["no_pattern_rejected"]=Decision(true,true,true,true,false,false,false,false,-1,false,-1)=="writable_pattern_unavailable";
        bool passed=true; foreach(bool result in matrix.Values) passed=passed && result;
        var paste=PasteTests();
        // Invalid text returns before any focus or clipboard adapter. This also
        // exercises the actual operation dispatcher without Windows I/O.
        var dispatch=Run(new Dictionary<string,object>{{"op","paste"},{"target",""},{"text","\0"}}) as PasteResult;
        paste["paste_operation_dispatch"]=dispatch!=null&&dispatch.code=="invalid_text"&&!dispatch.copied;
        bool pastePassed=true;foreach(bool result in paste.Values)pastePassed=pastePassed&&result;
        return new {ok=passed&&pastePassed, input_size=Marshal.SizeOf(typeof(INPUT)),
            plain=Plain("Safe words"), rejects_newline=!Plain("bad\ntext"), rejects_tab=!Plain("bad\ttext"),
            focus_policy_passed=passed, focus_policy=matrix,paste_policy_passed=pastePassed,paste_policy=paste};
    }
    static bool Plain(string text) {
        if (String.IsNullOrWhiteSpace(text) || text.Length>10000) return false;
        foreach(char c in text)
            if (Char.IsControl(c) || c=='\u2028' || c=='\u2029') return false;
        return true;
    }
    // Where a window shows square pictures and what they are called, to find the one of the person a chat is with.
    static object Pictures(IntPtr window) {
        var found=new List<object>();
        if (window==IntPtr.Zero) return new {ok=false, pictures=found};
        AutomationElement root=AutomationElement.FromHandle(window);
        var cache=new CacheRequest(); cache.Add(AutomationElement.NameProperty); cache.Add(AutomationElement.BoundingRectangleProperty);
        cache.AutomationElementMode=AutomationElementMode.None;
        using (cache.Activate()) {
            foreach (AutomationElement e in root.FindAll(TreeScope.Descendants,
                     new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.Image))) {
                var r=e.Cached.BoundingRectangle; string name=e.Cached.Name ?? "";
                if (r.IsEmpty || name.Length==0 || name.Length>200 || r.Width<16 || r.Width>400 || Math.Abs(r.Width-r.Height)>r.Width*0.15) continue;
                found.Add(new {name=name, left=(int)Math.Round(r.X), top=(int)Math.Round(r.Y), width=(int)Math.Round(r.Width), height=(int)Math.Round(r.Height)});
                if (found.Count>=600) break;
            }
        }
        return new {ok=true, pictures=found};
    }
    static object Run(Dictionary<string,object> command) {
        string op=command.ContainsKey("op") ? Convert.ToString(command["op"]) : "";
        if (op=="selftest") return SelfTest();
        if (op=="probe_paste") {
            IntPtr win; string pasteTarget, pasteReason, pasteCode; double px, py;
            if (PasteFocus(out win,out pasteTarget,out px,out py,out pasteReason,out pasteCode)!="")
                return No(pasteReason,pasteCode);
            return new {ok=true, editable=true, target=pasteTarget, app=WindowTitle(win), point=new {x=px,y=py}};
        }
        if (op=="pictures") return Pictures(command.ContainsKey("window")?new IntPtr(Convert.ToInt64(command["window"])):IntPtr.Zero);
        if (op=="paste") return Paste(command.ContainsKey("target")?Convert.ToString(command["target"]):"",
            command.ContainsKey("text")?Convert.ToString(command["text"]):"");
        IntPtr window; string reason, code; AutomationElement element=Focus(out window,out reason,out code);
        if (element==null) return No(reason,code);
        string target=Key(element,window);
        if (op=="probe") { var rect=element.Current.BoundingRectangle; return new {ok=true, editable=true, target=target, app=WindowTitle(window), point=new {x=rect.X+rect.Width/2,y=rect.Y+rect.Height/2}}; }
        if (op!="insert") return No("Unknown native operation.");
        string expected=command.ContainsKey("target") ? Convert.ToString(command["target"]) : "";
        string text=command.ContainsKey("text") ? Convert.ToString(command["text"]) : "";
        if (!Plain(text)) return No("The phrase is empty, too long, or contains control characters.");
        if (target!=expected) return No("Focus changed; this phrase was held.","focus_changed");
        INPUT[] inputs=new INPUT[text.Length*2];
        for(int i=0;i<text.Length;i++) {
            inputs[i*2].type=1; inputs[i*2].data.keyboard.scan=text[i]; inputs[i*2].data.keyboard.flags=4;
            inputs[i*2+1].type=1; inputs[i*2+1].data.keyboard.scan=text[i]; inputs[i*2+1].data.keyboard.flags=6;
        }
        // Check both foreground window and exact UIA field immediately before
        // sending. The helper never activates windows, pastes, or presses Enter.
        IntPtr finalWindow; string finalReason, finalCode;
        AutomationElement finalElement=Focus(out finalWindow,out finalReason,out finalCode);
        if(finalElement==null || finalWindow!=window || Key(finalElement,finalWindow)!=expected)
            return No("Focus changed; this phrase was held.","focus_changed");
        uint sent=SendInput((uint)inputs.Length,inputs,Marshal.SizeOf(typeof(INPUT)));
        if(sent!=inputs.Length) return new {ok=false, editable=true, partial=sent>0,
            reason="Windows did not accept the complete phrase. It will not be retried automatically."};
        return new {ok=true, inserted_chars=text.Length};
    }
    [STAThread] public static void Main(string[] args) {
        Console.InputEncoding=new System.Text.UTF8Encoding(false);
        Console.OutputEncoding=new System.Text.UTF8Encoding(false);
        var serializer=new JavaScriptSerializer(); serializer.MaxJsonLength=12001000;
        bool daemon=args!=null && args.Length>0 && args[0]=="--daemon";
        if (daemon) {
            string line;
            while ((line=Console.ReadLine())!=null) {
                if (line.Length==0) continue;
                try {
                    if (line.Length>12001000) { Console.WriteLine(serializer.Serialize(No("Invalid native request."))); Console.Out.Flush(); continue; }
                    var command=serializer.Deserialize<Dictionary<string,object>>(line);
                    Console.WriteLine(serializer.Serialize(Run(command)));
                } catch (Exception) {
                    Console.WriteLine(serializer.Serialize(No("The focused application does not expose a writable text field.","accessibility_provider_error")));
                }
                Console.Out.Flush();
            }
            return;
        }
        try {
            string line=Console.ReadLine();
            if(line==null || line.Length>12001000) { Console.WriteLine(serializer.Serialize(No("Invalid native request."))); return; }
            var command=serializer.Deserialize<Dictionary<string,object>>(line);
            Console.WriteLine(serializer.Serialize(Run(command)));
        } catch(Exception) { Console.WriteLine(serializer.Serialize(No("The focused application does not expose a writable text field.","accessibility_provider_error"))); }
    }
}
