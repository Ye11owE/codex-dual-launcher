using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using System.Web.Script.Serialization;
using System.Runtime.InteropServices;
using Data = System.Collections.Generic.Dictionary<string,object>;

[assembly:AssemblyTitle("Codex 启动器")]
[assembly:AssemblyDescription("本机双环境启动器")]
[assembly:AssemblyVersion("0.3.0.0")]

class Launcher {
    static readonly string Python = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, @".venv\Scripts\python.exe");
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    readonly Window win;
    readonly DispatcherTimer timer = new DispatcherTimer();
    readonly DispatcherTimer monitor = new DispatcherTimer();
    bool working, switching, closing, preview, polling;
    int clearScans, revision;
    string waiting = "", current = "";
    DateTime waitUntil;
    Data state;
    T Get<T>(string id) where T:class { return (T)win.FindName(id); }
    Button Btn(string id) {return Get<Button>(id);}
    void Set(string id,string text){Get<TextBlock>(id).Text=text;}
    void Show(string id,bool value){Get<UIElement>(id).Visibility=value?Visibility.Visible:Visibility.Collapsed;}
    static SolidColorBrush Brush(string hex){return new SolidColorBrush((Color)ColorConverter.ConvertFromString(hex));}
    static string Title(string key){return key=="official"?"官方订阅":"第三方中转";}
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool ShowWindowAsync(IntPtr hwnd,int cmd);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd,out int pid);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr hwnd,int command);
    static Data Target(Data snapshot,string key){
        if(snapshot==null || !snapshot.ContainsKey("windows"))return null;
        var targets=(Data)snapshot["windows"];
        return targets.ContainsKey(key)?(Data)targets[key]:null;
    }
    static bool SameWindow(Data a,Data b){
        return a!=null && b!=null && a["pid"].Equals(b["pid"]) && a["hwnd"].Equals(b["hwnd"]) && a["born"].Equals(b["born"]);
    }
    static bool CheckWindow(Data target,bool activate){
        try{
            int pid=Convert.ToInt32(target["pid"]),owner;
            var hwnd=new IntPtr(Convert.ToInt64(target["hwnd"]));
            using(var p=Process.GetProcessById(pid))using(var me=Process.GetCurrentProcess()){
                long born=(p.StartTime.ToUniversalTime().Ticks-621355968000000000L)/10000;
                if(p.SessionId!=me.SessionId || Math.Abs(born-Convert.ToInt64(target["born"]))>2 ||
                   !p.ProcessName.Equals("ChatGPT",StringComparison.OrdinalIgnoreCase) ||
                   p.MainModule.FileName.IndexOf(@"\WindowsApps\OpenAI.Codex_",StringComparison.OrdinalIgnoreCase)<0 ||
                   !IsWindowVisible(hwnd) || GetWindow(hwnd,4)!=IntPtr.Zero ||
                   GetWindowThreadProcessId(hwnd,out owner)==0 || owner!=pid || p.HasExited)return false;
                if(!activate)return true;
                if(IsIconic(hwnd))ShowWindowAsync(hwnd,9);
                return SetForegroundWindow(hwnd);
            }
        }catch(Exception){return false;}
    }
    static bool FocusLauncher() {
        var me=Process.GetCurrentProcess();
        foreach(var p in Process.GetProcessesByName(me.ProcessName)) using(p){
            try{
                if(p.Id==me.Id || p.SessionId!=me.SessionId || p.MainWindowHandle==IntPtr.Zero)continue;
                string exe=p.MainModule.FileName;
                if(!String.Equals(exe,me.MainModule.FileName,StringComparison.OrdinalIgnoreCase))continue;
                if(IsIconic(p.MainWindowHandle))ShowWindowAsync(p.MainWindowHandle,9);
                if(SetForegroundWindow(p.MainWindowHandle))return true;
            }catch(Exception){}
        }
        return false;
    }
    Launcher(bool render){
        preview=render;
        using(var s=Assembly.GetExecutingAssembly().GetManifestResourceStream("Launcher.xaml"))win=(Window)XamlReader.Load(s);
        Btn("Refresh").Click+=async (s,e)=>await Refresh();
        Btn("Official").Click+=async (s,e)=>await Select("official");
        Btn("Relay").Click+=async (s,e)=>await Select("relay");
        Btn("Details").Click+=async (s,e)=>await Details();
        Btn("Tools").Click+=async (s,e)=>await OpenTools();
        Btn("ToolRefresh").Click+=async (s,e)=>await Refresh();
        Btn("ToggleSync").Click+=async (s,e)=>await ChangeSync();
        Btn("ToolBack").Click+=(s,e)=>Back();
        Btn("Manual").Click+=(s,e)=>OpenResource(@"docs\guide.md",true);
        Btn("Maintenance").Click+=(s,e)=>OpenResource("manage.cmd",false);
        Btn("Back").Click+=(s,e)=>Back();
        Btn("Cancel").Click+=(s,e)=>CancelWait();
        Btn("TaskManager").Click+=(s,e)=>{
            try{Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"Taskmgr.exe")){UseShellExecute=true});}
            catch(Exception){Set("Advice","请按 Ctrl + Shift + Esc 打开任务管理器，在详细信息中核对 PID。");}
        };
        monitor.Interval=TimeSpan.FromSeconds(5);
        monitor.Tick+=async (s,e)=>await Poll();
        timer.Interval=TimeSpan.FromSeconds(1.8);
        timer.Tick+=async (s,e)=>{if(working || waiting=="")return;
            if(DateTime.UtcNow>waitUntil){CancelWait();Set("Summary","已停止等待，请重新选择启动方式");return;}
            await Refresh();};
        win.PreviewKeyDown+=async (s,e)=>{
            if(e.Key==Key.Escape){
                if(waiting!="")CancelWait();
                else if(Get<StackPanel>("Info").IsVisible || InTools()){if(!working)Back();}
                else if(!switching)win.Close();
                e.Handled=true;
            } else if(e.Key==Key.F5 && (InTools() || Get<StackPanel>("Dashboard").IsVisible) && waiting=="")await Refresh();
        };
        win.Closing+=(s,e)=>{if(switching){e.Cancel=true;win.WindowState=WindowState.Minimized;return;}closing=true;monitor.Stop();timer.Stop();waiting="";};
        if(!render){
            win.Loaded+=async (s,e)=>{monitor.Start();await Refresh();};
            win.Activated+=async (s,e)=>{
                if(state!=null && waiting=="" && (InTools() || Get<StackPanel>("Dashboard").IsVisible))await Refresh();
            };
        }
        Controls();
    }
    void Controls(){
        if(working)revision++; // Invalidate any pending passive scan.
        bool idle=!working && waiting=="";
        bool available=idle && state!=null && !(bool)state["restored"] && (bool)state["ready"];
        Btn("Refresh").IsEnabled=idle;
        foreach(string id in new[]{"Tools","ToolBack","ToolRefresh","Manual","Maintenance"})Btn(id).IsEnabled=idle;
        Btn("ToggleSync").IsEnabled=available && !(bool)state["busy"] && (string)state["sync"]!="blocked";
        Btn("Official").IsEnabled=available && (Target(state,"official")!=null || (string)state["sync"]!="blocked");
        Btn("Relay").IsEnabled=available && (Target(state,"relay")!=null || (string)state["sync"]!="blocked");
        Btn("Details").IsEnabled=idle;
        Show("Details",waiting=="");Show("Cancel",waiting!="");
        var bar=Get<ProgressBar>("Progress");bar.IsIndeterminate=switching || waiting!="";
        bar.Visibility=bar.IsIndeterminate?Visibility.Visible:Visibility.Hidden;
    }
    void Paint(Data next){
        state=next;current=(string)next["current"];
        bool blue=Target(next,"relay")!=null, green=Target(next,"official")!=null;
        bool warning=current!="" && !(bool)next["complete"];
        Set("Current",current==""?"Codex 未运行":current=="mixed"?"两个目录均有进程":
            current=="unknown"?"运行目录待确认":warning?(blue||green?"后端待确认":"Codex 在后台"):Title(current)+" · 运行中");
        Get<Border>("Badge").Background=Brush(warning?"#FFF0D7":blue?"#E4EEFF":green?"#DCF4EB":"#E8EDF4");
        Get<System.Windows.Shapes.Ellipse>("Dot").Fill=Brush(warning?"#B85D0A":blue?"#285FCE":green?"#08795F":"#78889C");
        Get<Border>("GreenCard").BorderBrush=Brush(green?"#60C1A2":"#DFE6EF");
        Get<Border>("BlueCard").BorderBrush=Brush(blue?"#82A9F1":"#DFE6EF");
        Show("Alert",warning);
        Set("Activity",(string)next["activity"]);Set("Processes",(string)next["processes"]);
        Set("Advice",blue||green?"可以返回已有窗口。切换前请保存任务，从托盘退出客户端并关闭独立命令行。":
            "请检查系统托盘和独立命令行。相关进程退出前不会启动或同步。");
        foreach(string key in new[]{"official","relay"}){
            string action=Target(next,key)!=null?"返回 Codex":warning?"等待启动"+Title(key):
                ((green||blue)?"切换到":"启动")+Title(key);
            Set(key=="official"?"GreenAction":"BlueAction",action);
        }
        string sync=(string)next["sync"],last=(string)next["last"];
        Set("Summary",sync=="on"?"对话与项目同步已开启":sync=="off"?"同步已暂停":"上次同步中断，已暂停启动");
        Set("Note",sync=="blocked"?"请先检查同步恢复记录，保留原文件。":sync=="off"?"两个环境将独立保存后续对话。":last==""?"下次启动时同步":"上次写入  "+last);
        if(next.ContainsKey("ready") && !(bool)next["ready"]){Set("Summary","尚未完成首次配置");Set("Note","请先运行 manage.cmd 进行迁移。");}
        if((bool)next["restored"]){Set("Summary","双环境入口已停用");Set("Note","已恢复迁移前的设置。");}
        bool on=sync=="on";
        string label=on?"已开启"+(last==""?"":"    上次写入  "+last):sync=="off"?"已关闭":"同步中断";
        Set("SyncState",label);
        Get<TextBlock>("SyncState").Foreground=Brush(on?"#146A57":sync=="off"?"#52657F":"#A55416");
        Btn("ToggleSync").Content=sync=="blocked"?"暂不可用":on?"暂停同步":"开启同步";
        Set("SyncHint",(bool)next["restored"]?"已恢复迁移前的设置，双环境入口已停用。":
            sync=="blocked"?"请保留两个环境和 HistorySync 目录中的恢复记录，先检查上次中断的同步。":
            !(bool)next["ready"]?"请先完成首次配置。":
            (bool)next["busy"]?"要更改同步设置，请完全退出 Codex、命令行和两个管理器，再刷新状态。":
            on?"启动时从另一环境同步本地对话和项目分组。暂停后会保留已复制的内容。":
            "开启后，下次启动时会复制所有符合条件的本地对话和项目分组。请先备份两个环境。" );
        if(waiting!="")Waiting();Controls();
    }
    void Waiting(){
        Set("Summary","等待切换到"+Title(waiting));
        var names=(string)state[waiting];
        Set("Note",names==""?"正在再次确认相关进程已退出…":"请完全退出 "+names+"，退出后将自动继续。");
    }
    void CancelWait(){
        timer.Stop();clearScans=0;waiting="";if(state!=null)Paint(state);else Controls();
    }
    bool InTools(){return Get<StackPanel>("ToolPage").Visibility==Visibility.Visible;}
    async Task OpenTools(){
        if(working || closing || waiting!="")return;
        Show("Dashboard",false);Show("ToolPage",true);
        await Refresh();
        if(InTools())Btn("ToolBack").Focus();
    }
    async Task ChangeSync(){
        if(!InTools() || !Btn("ToggleSync").IsEnabled || closing)return;
        working=true;switching=true;Controls();
        Set("SyncHint","正在核对环境，请在确认窗口中选择是否更改设置。");
        try{Paint(await Run((string)state["sync"]=="on"?"panel-sync-off":"panel-sync-on"));}
        catch(Exception ex){Error(ex);}
        finally{switching=false;working=false;Controls();}
    }
    void OpenResource(string name,bool manual){
        string path=Path.Combine(Root,name);
        try{
            if(manual && File.Exists(path)){
                Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"notepad.exe"),"\""+path+"\""){UseShellExecute=false});
            }else if(!manual && (File.Exists(path) || Directory.Exists(path))){
                Process.Start(new ProcessStartInfo(path){UseShellExecute=true,WorkingDirectory=Root});
            }else throw new FileNotFoundException();
        }catch(Exception){Info("无法打开", "请检查启动器文件夹里的「"+name+"」是否完整。");}
    }
    void Info(string title,string message){
        if(closing)return;
        win.WindowState=WindowState.Normal;win.Activate();
        Set("InfoTitle",title);Get<TextBox>("Report").Text=message;Get<TextBox>("Report").ScrollToHome();
        Show("ToolPage",false);Show("Dashboard",false);Show("Info",true);Btn("Back").Focus();
    }
    async void Back(){
        Show("ToolPage",false);Show("Info",false);Show("Dashboard",true);Controls();
        await Refresh(true);
    }
    void Error(Exception ex){
        CancelWait();
        Info("操作未完成",ex is ApplicationException?ex.Message:"无法完成本地检查。请确认启动器文件完整，请重新运行 install.cmd 检查运行环境。");
    }
    Task<Data> Run(string command){
        if(preview){
            if(fake!=null)return Task.FromResult(fake(command));
            throw new InvalidOperationException();
        }
        return Task.Run(()=>{
            var psi=new ProcessStartInfo(Python,"-I -B -X utf8 \""+Path.Combine(Root,"app","modes.py")+"\" "+command){
                UseShellExecute=false,RedirectStandardOutput=true,StandardOutputEncoding=Encoding.UTF8,
                CreateNoWindow=true,WorkingDirectory=Root};
            Data result=null;
            using(var p=Process.Start(psi)){
                var json=new JavaScriptSerializer();string line;
                while((line=p.StandardOutput.ReadLine())!=null){
                    Data item=json.Deserialize<Data>(line);
                    if(item.ContainsKey("progress")){
                        string text=(string)item["progress"];
                        win.Dispatcher.BeginInvoke(new Action(()=>Set("Note",text)));
                    }else {result=item;break;}
                }
                p.WaitForExit();
                if(result!=null && result.ContainsKey("error"))throw new ApplicationException((string)result["error"]);
                if(result==null||p.ExitCode!=0)throw new InvalidOperationException();
                return result;
            }
        });
    }
    // Passive scans must never disable buttons or overwrite a newer user action.
    bool CanPoll(){return !working && !closing && waiting=="" && win.WindowState!=WindowState.Minimized
        && (InTools() || Get<StackPanel>("Dashboard").IsVisible);}
    async Task Poll(){
        if(polling || !CanPoll())return;
        polling=true;int ticket=revision;
        try{
            var next=await Run("panel");
            if(ticket==revision && CanPoll())Paint(next);
        }catch(Exception){if(ticket==revision && CanPoll())Unavailable();}
        finally{polling=false;}
    }
    void Unavailable(){
        state=null;current="";Show("Alert",false);Set("Current","状态待确认");
        Set("Summary","暂时无法读取状态");Set("Note","请点右上角刷新，或查看详细检查。");
        Set("SyncHint","无法核对进程，已暂停操作。请刷新状态。");Set("SyncState","状态待确认");Controls();
    }
    async Task Refresh(bool returning=false){
        if(working||closing)return;
        working=true;Controls();
        try{
            var next=await Run("panel");if(closing)return;Paint(next);
            if(waiting!=""){
                if(Target(next,waiting)!=null || !(bool)next["ready"] || (bool)next["restored"] || (string)next["sync"]=="blocked"){CancelWait();return;}
                if(DateTime.UtcNow>waitUntil){CancelWait();Set("Summary","已停止等待，请重新选择启动方式");return;}
                clearScans=(string)next[waiting]==""?clearScans+1:0;
                if(clearScans>=2){
                    var goal=waiting;CancelWait();await Launch(goal);
                }
            }
        }catch(Exception ex){
            if(!returning)Error(ex);
            else Unavailable();
        }finally{working=false;Controls();}
    }
    async Task Select(string key){
        if(working||waiting!=""||closing)return;
        working=true;Controls();
        try{
            var next=await Run("panel");if(closing)return;
            var expected=Target(state,key);var target=Target(next,key);Paint(next);
            if(expected!=null){
                if(!SameWindow(expected,target)){
                    Set("Note","窗口已经变化，请确认当前状态后重新选择。");return;
                }
                if(!preview && CheckWindow(target,true)){win.Close();return;}
                throw new ApplicationException("请从任务栏或系统托盘打开现有窗口。未启动新实例。");
            }
            if(target!=null || !(bool)next["ready"] || (bool)next["restored"] || (string)next["sync"]=="blocked")return;
            if((string)next[key]!=""){
                clearScans=0;waiting=key;waitUntil=DateTime.UtcNow.AddMinutes(10);Waiting();timer.Start();return;
            }
            await Launch(key);
        }catch(Exception ex){Error(ex);}finally{working=false;Controls();}
    }
    async Task Launch(string key){
        switching=true;Controls();Set("Summary","正在启动"+Title(key));Set("Note","正在检查配置…");
        try{
            var result=await Run("panel-"+key);
            if(!result.ContainsKey("done")||!(bool)result["done"])throw new InvalidOperationException();
        }finally{switching=false;Controls();}
        win.Close();
    }
    async Task Details(){
        if(working||closing)return;working=true;Controls();Set("Summary","正在核对本地环境…");
        try{var report=await Run("details");Info("详细检查",(string)report["text"]);}
        catch(Exception ex){Error(ex);}finally{working=false;if(state!=null)Paint(state);else Controls();}
    }
    Func<string,Data> fake;
    static void Assert(bool condition){if(!condition)throw new ApplicationException("UI state check failed");}
    static Data SampleWindow(){return new Data{{"pid",123},{"hwnd",456},{"born",789L}};}
    static void TestFlow(string key){
        var l=new Launcher(true);
        var d=new Data{{"complete",false},{"activity",""},{"processes",""},{"windows",new Data()},{"current",""},{"sync","on"},{"last",""},{"restored",false},{"ready",true},{"busy",false},{"official","Codex"},{"relay","Codex"}};
        int runs=0;
        l.fake=cmd=>{
            if(cmd=="panel")return d;
            if(cmd=="panel-sync-off" || cmd=="panel-sync-on"){d["sync"]=cmd=="panel-sync-off"?"off":"on";return d;}
            if(cmd=="details")return new Data{{"text","diagnostic"}};
            Assert(cmd=="panel-"+key);runs++;return new Data{{"done",true}};
        };
        var mixed=new Data(d);mixed["current"]="mixed";mixed["busy"]=true;
        mixed["windows"]=new Data{{key,SampleWindow()}};l.Paint(mixed);
        Assert(l.Get<Border>("Alert").Visibility==Visibility.Visible && !l.Btn("ToggleSync").IsEnabled);
        Assert(l.Get<TextBlock>(key=="relay"?"BlueAction":"GreenAction").Text=="返回 Codex");
        Assert(l.Get<TextBlock>(key=="relay"?"GreenAction":"BlueAction").Text.StartsWith("等待启动"));
        var replaced=SampleWindow();replaced["born"]=790L;
        Assert(SameWindow(SampleWindow(),SampleWindow()) && !SameWindow(replaced,SampleWindow()));
        d[key]="";l.Select(key).GetAwaiter().GetResult();Assert(runs==0 && l.waiting=="");
        d[key]="Codex";l.Paint(d);
        l.OpenTools().GetAwaiter().GetResult();Assert(l.InTools() && l.Btn("ToggleSync").IsEnabled);
        l.ChangeSync().GetAwaiter().GetResult();Assert((string)d["sync"]=="off");
        l.ChangeSync().GetAwaiter().GetResult();Assert((string)d["sync"]=="on");
        foreach(string flag in new[]{"busy","restored","ready"}){
            d[flag]=flag!="ready";l.Paint(d);Assert(!l.Btn("ToggleSync").IsEnabled);d[flag]=flag=="ready";
        }
        d["sync"]="blocked";l.Paint(d);Assert(!l.Btn("ToggleSync").IsEnabled);d["sync"]="on";
        l.Back();Assert(!l.InTools());
        l.Paint(d);l.Details().GetAwaiter().GetResult();Assert(l.Get<TextBox>("Report").Text=="diagnostic");l.Back();
        l.Select(key).GetAwaiter().GetResult();Assert(l.waiting==key && l.timer.IsEnabled && runs==0);
        l.Select(key).GetAwaiter().GetResult();Assert(runs==0);l.CancelWait();Assert(!l.timer.IsEnabled && l.waiting=="");
        d["sync"]="blocked";l.Paint(d);Assert(!l.Btn(key=="relay"?"Relay":"Official").IsEnabled);
        d["sync"]="on";l.Select(key).GetAwaiter().GetResult();Assert(l.waiting==key);
        d["windows"]=new Data{{key,SampleWindow()}};l.Refresh().GetAwaiter().GetResult();
        Assert(runs==0 && l.waiting=="" && !l.timer.IsEnabled);
        d["windows"]=new Data();l.Paint(d);l.Select(key).GetAwaiter().GetResult();Assert(l.waiting==key);
        d[key]="";l.Refresh().GetAwaiter().GetResult();Assert(runs==0 && l.clearScans==1);
        d[key]="Codex";l.Refresh().GetAwaiter().GetResult();Assert(runs==0 && l.clearScans==0);
        d[key]="";l.Refresh().GetAwaiter().GetResult();Assert(runs==0);
        l.Refresh().GetAwaiter().GetResult();Assert(runs==1 && !l.timer.IsEnabled);
    }
    void Capture(string path,string mode){
        bool relay=mode=="waiting" || mode=="relay" || mode=="mixed";
        Paint(new Data{{"complete",relay && mode!="mixed"},{"windows",relay?new Data{{"relay",SampleWindow()}}:new Data()},
            {"activity","第三方中转有窗口   ·   官方订阅仅后台"},{"processes","第三方中转  ·  可见窗口  ·  chatgpt.exe  PID 123\n官方订阅  ·  后端服务  ·  codex.exe  PID 234"},
            {"current",mode=="tools"?"":mode=="waiting"?"relay":mode},{"sync","on"},{"last","2026-01-01 10:00  ·  第三方中转"},{"restored",false},{"ready",true},{"busy",false},{"official","CC Switch、Codex"},{"relay","Codex"}});
        if(mode=="tools"){Show("Dashboard",false);Show("ToolPage",true);}
        if(mode=="waiting"){waiting="official";Waiting();Controls();}
        var view=Get<Grid>("Shell");view.Measure(new Size(658,Double.PositiveInfinity));
        var size=new Size(658,Math.Ceiling(view.DesiredSize.Height));view.Arrange(new Rect(size));view.UpdateLayout();
        var dv=new DrawingVisual();using(var c=dv.RenderOpen()){
            c.DrawRectangle(win.Background,null,new Rect(size));
            c.DrawRectangle(new VisualBrush(view),null,new Rect(28,24,view.ActualWidth,view.ActualHeight));
        }
        var bmp=new RenderTargetBitmap((int)size.Width,(int)size.Height,96,96,PixelFormats.Pbgra32);bmp.Render(dv);
        var png=new PngBitmapEncoder();png.Frames.Add(BitmapFrame.Create(bmp));using(var f=File.Create(path))png.Save(f);
    }
    [STAThread] static int Main(string[] args){
        bool test=args.Length>0;
        try{
            var app=new Application();
            if(test){
                if(args.Length==1 && args[0]=="--selftest"){
                    app.ShutdownMode=ShutdownMode.OnExplicitShutdown;TestFlow("official");TestFlow("relay");return 0;}
                if(args.Length==2 && args[0]=="--render" && (args[1]=="mixed" || args[1]=="relay" || args[1]=="waiting" || args[1]=="idle" || args[1]=="tools")){
                    new Launcher(true).Capture(Path.Combine(Root,"preview-"+args[1]+".png"),args[1]=="idle"?"":args[1]);return 0;}
                if(args.Length==1 && args[0]=="--check"){
                    var l=new Launcher(false);var d=l.Run("panel").GetAwaiter().GetResult();l.Paint(d);
                    foreach(var item in (Data)d["windows"])if(!CheckWindow((Data)item.Value,false))return 5;
                    if(l.Run("details").GetAwaiter().GetResult()["text"].ToString().Length<10)return 2;
                    return (bool)d["restored"]?3:0;
                }
                return 4;
            }
            bool first;
            using(var mutex=new Mutex(true,@"Local\CodexDualLauncherDashboard",out first)){
                if(!first){FocusLauncher();return 0;}
                return app.Run(new Launcher(false).win);
            }
        }catch(Exception ex){
            if(test)Console.Error.WriteLine(ex.ToString());
            else MessageBox.Show("启动器未能打开。请在原目录重新运行 install.cmd。","Codex 启动器");
            return 1;
        }
    }
}
