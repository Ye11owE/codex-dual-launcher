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
[assembly:AssemblyVersion("0.4.0.0")]

class Launcher {
    static readonly string Portable = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, @"app\runtime\python.exe");
    static readonly string Python = File.Exists(Portable)?Portable:Path.Combine(AppDomain.CurrentDomain.BaseDirectory, @".venv\Scripts\python.exe");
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
    [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr hwnd,int index);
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
                   (!p.ProcessName.Equals("ChatGPT",StringComparison.OrdinalIgnoreCase) &&
                    !p.ProcessName.Equals("Codex",StringComparison.OrdinalIgnoreCase)) ||
                   p.MainModule.FileName.IndexOf(@"\WindowsApps\OpenAI.Codex_",StringComparison.OrdinalIgnoreCase)<0 ||
                   !IsWindowVisible(hwnd) || (GetWindowLong(hwnd,-20)&0x80)!=0 ||
                   (GetWindow(hwnd,4)!=IntPtr.Zero && (GetWindowLong(hwnd,-20)&0x40000)==0) ||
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
        Btn("Manual").Click+=(s,e)=>OpenManual();
        Btn("Maintenance").Click+=async (s,e)=>await OpenSetup();
        Btn("SetupNow").Click+=async (s,e)=>await OpenSetup();
        Btn("SetupBack").Click+=(s,e)=>Back();
        Btn("Detect").Click+=async (s,e)=>await OpenSetup();
        Btn("ChooseCockpit").Click+=(s,e)=>Browse("Cockpit","cockpit-tools.exe");
        Btn("ChooseSwitch").Click+=(s,e)=>Browse("Switch","cc-switch.exe");
        foreach(string id in new[]{"Cockpit","Switch"}){
            Get<ComboBox>(id+"Path").AddHandler(TextBox.TextChangedEvent,new TextChangedEventHandler((s,e)=>EditPath(id)));
        }
        Btn("CheckSetup").Click+=async (s,e)=>await Configure(false);
        Btn("ApplySetup").Click+=async (s,e)=>await Configure(true);
        Btn("Shortcut").Click+=async (s,e)=>await Maintenance(false);
        Btn("Restore").Click+=async (s,e)=>await Maintenance(true);
        Btn("Back").Click+=(s,e)=>Back();
        Btn("Cancel").Click+=(s,e)=>CancelWait();
        Btn("TaskManager").Click+=(s,e)=>{
            try{Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"Taskmgr.exe")){UseShellExecute=true});}
            catch(Exception){Set("Advice","请按 Ctrl + Shift + Esc 打开任务管理器，在详细信息中核对 PID。");}
        };
        monitor.Interval=TimeSpan.FromSeconds(2);
        monitor.Tick+=async (s,e)=>await Poll();
        timer.Interval=TimeSpan.FromSeconds(1.8);
        timer.Tick+=async (s,e)=>{if(working || waiting=="")return;
            if(DateTime.UtcNow>waitUntil){CancelWait();Set("Summary","已停止等待，请重新选择启动方式");return;}
            await Refresh();};
        win.PreviewKeyDown+=async (s,e)=>{
            if(e.Key==Key.Escape){
                if(waiting!="")CancelWait();
                else if(Get<StackPanel>("Info").IsVisible || InTools() || InSetup()){if(!working)Back();}
                else if(!switching)win.Close();
                e.Handled=true;
            } else if(e.Key==Key.F5 && (InTools() || Get<StackPanel>("Dashboard").IsVisible) && waiting=="")await Refresh();
        };
        win.Closing+=(s,e)=>{if(switching){e.Cancel=true;win.WindowState=WindowState.Minimized;return;}closing=true;monitor.Stop();timer.Stop();waiting="";};
        win.MaxHeight=SystemParameters.WorkArea.Height;
        if(!render){
            win.Loaded+=async (s,e)=>{monitor.Start();await Refresh();
                if(state!=null && !Ready() && !(bool)state["restored"])await OpenSetup();};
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
        SetupControls();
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
        bool visible=next.ContainsKey("visible") && (bool)next["visible"];
        bool paired=next.ContainsKey("paired") && ((System.Collections.ICollection)next["paired"]).Count>0;
        string verified=next.ContainsKey("verified")?(string)next["verified"]:"";
        Set("Current",current==""?"Codex 未运行":current=="mixed"?"两个目录均有进程":
            current=="unknown" && verified!=""?Title(verified)+" · 运行中":current=="unknown"?(paired?"运行中 · 另有待核对进程":visible?"窗口已打开 · 目录待核对":"进程已检测 · 目录待核对"):
            warning?(blue||green?"窗口已打开 · 后端待核对":visible?"窗口已打开 · 待核对":"Codex 在后台"):Title(current)+" · 运行中");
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
        if(next.ContainsKey("ready") && !(bool)next["ready"]){Set("Summary","尚未完成首次配置");Set("Note","打开首次设置，查找管理器并检查配置。");}
        Show("SetupNow",!Ready() && !(bool)next["restored"]);
        if(InSetup()){
            if(checkedPaths && (bool)next["busy"]){checkedPaths=false;Notice("检测到新进程，请完全退出后重新检查。");}
            SetupLabels();
        }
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
    bool InSetup(){return Get<StackPanel>("Setup").Visibility==Visibility.Visible;}
    bool Ready(){return state!=null && (bool)state["ready"];}
    bool checkedPaths, filling;
    string verifiedOfficial,verifiedRelay;
    string Field(string id){return Get<ComboBox>(id+"Path").Text.Trim();}
    void Notice(string text,string color="#EFF4FA",string ink="#3E526D"){
        Set("SetupStatus",text);Get<Border>("SetupNotice").Background=Brush(color);
        Get<TextBlock>("SetupStatus").Foreground=Brush(ink);
    }
    void SetupControls(){
        bool idle=!working && waiting=="";
        foreach(string id in new[]{"SetupBack","Detect","ChooseCockpit","ChooseSwitch","CheckSetup","SetupNow","Shortcut"})
            Btn(id).IsEnabled=idle;
        foreach(string id in new[]{"CockpitPath","SwitchPath"})Get<ComboBox>(id).IsEnabled=idle;
        Btn("ApplySetup").IsEnabled=idle && checkedPaths && state!=null && !(bool)state["busy"];
        Btn("Restore").IsEnabled=idle && state!=null && state.ContainsKey("canRestore") &&
            (bool)state["canRestore"] && !(bool)state["restored"];
    }
    void SetupLabels(){
        bool ready=Ready();
        Set("SetupTitle",ready?"环境设置":"首次设置");
        Set("SetupStep",ready?"更新程序位置":"迁移前检查");
        Set("SetupHelp",ready?"此电脑已完成迁移。保存只会更新两款管理器的启动路径，保留账号、配置和历史。":
            "请先备份 .codex、.cc-switch 和 .cockpit_tools。确认迁移后，官方账号使用原目录，第三方 API 使用独立目录。对话同步默认关闭。");
        Btn("ApplySetup").Content=ready?"保存路径":"确认迁移";
        string active=state!=null && state.ContainsKey("active")?(string)state["active"]:"";
        Set("SetupLive",state==null?"无法读取状态，请重新检查。":
            active!=""?"请先退出 "+active:"相关程序已退出");
    }
    void EditPath(string id){
        if(filling || working || !InSetup())return;
        var field=Get<ComboBox>(id+"Path");
        if((string)field.Tag==field.Text)return;
        field.Tag=field.Text;
        checkedPaths=false;Set(id+"Origin","手动选择");
        Notice("路径已修改，请重新检查配置。");SetupControls();
    }
    void Browse(string id,string name){
        var file=new Microsoft.Win32.OpenFileDialog{Title="选择 "+name,Filter=name+"|"+name,CheckFileExists=true};
        if(file.ShowDialog(win)==true){Get<ComboBox>(id+"Path").Text=file.FileName;EditPath(id);}
    }
    void Choices(string id,object list){
        var field=Get<ComboBox>(id+"Path");field.Items.Clear();field.Text="";
        string origin="未找到，请浏览选择";
        foreach(Data item in (System.Collections.IEnumerable)list){
            if(field.Items.Count==0)origin=(string)item["origin"];
            field.Items.Add((string)item["path"]);
        }
        if(field.Items.Count>0)field.SelectedIndex=0;
        field.Tag=field.Text;
        if(field.Items.Count>1)origin+="  ·  共 "+field.Items.Count+" 个位置";
        Set(id+"Origin",origin);
    }
    async Task OpenSetup(){
        if(working || closing || waiting!="")return;
        working=true;checkedPaths=false;Controls();
        Show("Setup",true);Show("ToolPage",false);Show("Dashboard",false);
        SetupLabels();Notice("正在查找管理器、安装记录和快捷方式…");
        try{
            var result=await Run("discover",new Data());
            filling=true;Choices("Cockpit",result["official"]);Choices("Switch",result["relay"]);
            Notice(Field("Cockpit")!="" && Field("Switch")!=""?
                "已找到两款管理器。点击「检查配置」先做只读检查。":"未找到的程序可点「浏览」选择。请先安装并配置好两款管理器。");
        }catch(Exception ex){SetupError(ex);}
        finally{filling=false;working=false;Controls();}
    }
    void SetupError(Exception ex){
        checkedPaths=false;
        Notice(ex is ApplicationException?ex.Message:"无法完成检查，请确认安装包已完整解压。","#FFF0DF","#894310");
    }
    bool Confirm(string message,string title){
        return MessageBox.Show(win,message,title,MessageBoxButton.YesNo,MessageBoxImage.Warning,
            MessageBoxResult.No)==MessageBoxResult.Yes;
    }
    async Task Configure(bool apply){
        if(working || closing || !InSetup() || (apply && !checkedPaths))return;
        if(apply && (verifiedOfficial!=Field("Cockpit") || verifiedRelay!=Field("Switch"))){
            checkedPaths=false;Notice("路径已变化，请重新检查。");Controls();return;
        }
        bool ready=Ready();
        var data=new Data{{"official",Field("Cockpit")},{"relay",Field("Switch")},{"ready",ready},{"confirm",apply}};
        working=true;switching=apply;Controls();
        try{
            if(apply && !preview && !Confirm("Cockpit Tools\n"+Field("Cockpit")+"\n\nCC Switch\n"+Field("Switch")+
                (ready?"\n\n确认信任这两个程序并保存路径？":
                "\n\n启动器将备份相关设置，把当前直连配置和密钥复制到 .codex-relay，并清除默认目录的中转覆盖。CC Switch 将使用独立目录，关闭保留官方登录和统一历史。Cockpit 将关闭启动恢复接管，开启切号后启动，保留自动切号策略。\n\n请确认已备份原目录并信任以上程序。继续迁移？"),
                ready?"保存管理器路径":"确认首次迁移"))return;
            checkedPaths=false;
            Notice(apply?"正在核对并保存，请稍候…":"正在检查程序路径、客户端和本机配置…");
            var result=await Run(apply?"apply":"check",data);
            if(!apply){
                Paint(await Run("panel"));
                if(Ready()!=ready || (bool)state["busy"] || (bool)state["restored"])
                    throw new ApplicationException("状态已变化，请退出相关程序后重新检查。");
                verifiedOfficial=(string)data["official"];verifiedRelay=(string)data["relay"];
                checkedPaths=(bool)result["checked"];
                Notice(ready?"路径检查通过，可以保存。":"检查通过。请确认已备份，再点击「确认迁移」。","#DFF5EC","#10674F");
            }else{
                if(!(bool)result["done"])throw new InvalidOperationException();
                Paint(await Run("panel"));
                Show("Setup",false);Show("Dashboard",true);
                Set("Note",ready?"已更新管理器路径。":"首次设置完成。可以选择一个环境启动。");
            }
        }catch(Exception ex){SetupError(ex);}
        finally{working=false;switching=false;Controls();}
    }
    async Task Maintenance(bool restore){
        if(working || closing || !InTools())return;
        working=true;switching=true;Controls();
        try{
            if(restore && !preview && !Confirm("请先备份当前配置。恢复会将两个管理器改回原来的共用配置，可能再次互相覆盖，并停用双环境入口。中转目录和已同步的聊天会保留。\n\n确认继续恢复？","恢复迁移前设置"))return;
            var result=await Run(restore?"restore":"shortcut",new Data{{"confirm",true}});
            if(!(bool)result["done"])throw new InvalidOperationException();
            Paint(await Run("panel"));
            if(!preview)MessageBox.Show(win,restore?"已恢复原设置，双环境入口已停用。":"已创建桌面快捷方式。","Codex 启动器");
        }catch(Exception ex){Error(ex);}
        finally{working=false;switching=false;Controls();}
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
    void OpenManual(){
        const string name=@"docs\guide.md";
        string path=Path.Combine(Root,name);
        try{
            if(File.Exists(path)){
                Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"notepad.exe"),"\""+path+"\""){UseShellExecute=false});
            }else throw new FileNotFoundException();
        }catch(Exception){Info("无法打开", "请检查启动器文件夹里的「"+name+"」是否完整。");}
    }
    void Info(string title,string message){
        if(closing)return;
        win.WindowState=WindowState.Normal;win.Activate();
        Set("InfoTitle",title);Get<TextBox>("Report").Text=message;Get<TextBox>("Report").ScrollToHome();
        Show("Setup",false);Show("ToolPage",false);Show("Dashboard",false);Show("Info",true);Btn("Back").Focus();
    }
    async void Back(){
        Show("Setup",false);Show("ToolPage",false);Show("Info",false);Show("Dashboard",true);Controls();
        await Refresh(true);
    }
    void Error(Exception ex){
        CancelWait();
        Info("操作未完成",ex is ApplicationException?ex.Message:"无法完成本地检查。请确认已完整解压，保留主程序和 app 文件夹。");
    }
    Task<Data> Run(string command,Data request=null){
        if(preview){
            if(fake!=null)return Task.FromResult(fake(command));
            throw new InvalidOperationException();
        }
        return Task.Run(()=>{
            string script=request==null?"modes.py":"configure.py";
            var psi=new ProcessStartInfo(Python,"-I -B -X utf8 \""+Path.Combine(Root,"app",script)+"\" "+command){
                UseShellExecute=false,RedirectStandardInput=request!=null,RedirectStandardOutput=true,StandardOutputEncoding=Encoding.UTF8,
                CreateNoWindow=true,WorkingDirectory=Root};
            Data result=null;
            using(var p=Process.Start(psi)){
                var json=new JavaScriptSerializer();string line;
                if(request!=null){
                    var bytes=Encoding.UTF8.GetBytes(json.Serialize(request)+"\n");
                    p.StandardInput.BaseStream.Write(bytes,0,bytes.Length);
                    p.StandardInput.Close();
                }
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
        && (InTools() || InSetup() || Get<StackPanel>("Dashboard").IsVisible);}
    async Task Poll(){
        if(polling || !CanPoll())return;
        polling=true;int ticket=revision;
        try{
            var next=await Run("panel");
            if(ticket==revision && CanPoll()){
                if(InSetup() && (Ready()!=(bool)next["ready"] || (bool)next["restored"]))
                    checkedPaths=false;
                Paint(next);
            }
        }catch(Exception){if(ticket==revision && CanPoll())Unavailable();}
        finally{polling=false;}
    }
    void Unavailable(){
        state=null;current="";checkedPaths=false;if(InSetup())SetupLabels();Show("Alert",false);Set("Current","状态待确认");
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
    static void TestSetup(){
        var l=new Launcher(true);
        var d=new Data{{"complete",false},{"activity",""},{"processes",""},{"windows",new Data()},{"current",""},{"sync","off"},{"last",""},{"restored",false},{"ready",false},{"busy",false},{"official",""},{"relay",""},{"canRestore",false}};
        int applied=0;
        l.fake=cmd=>{
            if(cmd=="discover")return new Data{{"official",new[]{new Data{{"path","A"},{"origin","test"}}}},{"relay",new[]{new Data{{"path","B"},{"origin","test"}}}}};
            if(cmd=="panel")return d;
            if(cmd=="check")return new Data{{"checked",true}};
            if(cmd=="apply"){d["ready"]=true;d["canRestore"]=true;applied++;}
            else if(cmd=="restore")d["restored"]=true;
            else Assert(cmd=="shortcut");
            return new Data{{"done",true}};
        };
        l.Paint(d);l.OpenSetup().GetAwaiter().GetResult();
        Assert(l.InSetup() && l.Field("Cockpit")=="A" && l.Field("Switch")=="B");
        l.Configure(true).GetAwaiter().GetResult();Assert(applied==0);
        l.Configure(false).GetAwaiter().GetResult();Assert(l.Btn("ApplySetup").IsEnabled);
        l.Get<ComboBox>("SwitchPath").Text="changed";l.EditPath("Switch");Assert(!l.Btn("ApplySetup").IsEnabled);
        l.Configure(false).GetAwaiter().GetResult();l.Configure(true).GetAwaiter().GetResult();
        Assert(applied==1 && l.Ready() && !l.InSetup());
        l.OpenTools().GetAwaiter().GetResult();l.Maintenance(false).GetAwaiter().GetResult();
        l.Maintenance(true).GetAwaiter().GetResult();Assert(!l.Btn("Restore").IsEnabled);
    }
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
            {"current",mode=="tools"?"":mode=="waiting"?"relay":mode=="setup"?"":mode},{"canRestore",true},{"sync","on"},{"last","2026-01-01 10:00  ·  第三方中转"},{"restored",false},{"ready",true},{"busy",false},{"official","CC Switch、Codex"},{"relay","Codex"}});
        if(mode=="setup"){
            filling=true;Show("Dashboard",false);Show("Setup",true);state["ready"]=false;SetupLabels();
            Choices("Cockpit",new[]{new Data{{"path",@"C:\Program Files\Cockpit Tools\cockpit-tools.exe"},{"origin","Windows 安装记录"}}});
            Choices("Switch",new[]{new Data{{"path",@"D:\Apps\CC Switch\cc-switch.exe"},{"origin","快捷方式"}}});
            filling=false;Notice("已找到两款管理器。点击「检查配置」先做只读检查。");Controls();
        }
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
                    app.ShutdownMode=ShutdownMode.OnExplicitShutdown;TestSetup();TestFlow("official");TestFlow("relay");return 0;}
                if(args.Length==2 && args[0]=="--render" && (args[1]=="setup" || args[1]=="mixed" || args[1]=="relay" || args[1]=="waiting" || args[1]=="idle" || args[1]=="tools")){
                    new Launcher(true).Capture(Path.Combine(Root,"preview-"+args[1]+".png"),args[1]=="idle"?"":args[1]);return 0;}
                if(args.Length==1 && args[0]=="--check-setup"){
                    var l=new Launcher(false);
                    var data=l.Run("discover",new Data()).GetAwaiter().GetResult();
                    l.filling=true;
                    l.Choices("Cockpit",data["official"]);l.Choices("Switch",data["relay"]);
                    l.Paint(l.Run("panel").GetAwaiter().GetResult());
                    foreach(var item in (Data)l.state["windows"])if(!CheckWindow((Data)item.Value,false))return 5;
                    return 0;
                }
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
            else MessageBox.Show("启动器未能打开。请完整解压后重试。","Codex 启动器");
            return 1;
        }
    }
}
