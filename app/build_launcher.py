from pathlib import Path
from PIL import Image,ImageDraw
import os,subprocess,tempfile

root=Path(__file__).resolve().parent
framework=Path(os.environ['SystemRoot'])/'Microsoft.NET/Framework64/v4.0.30319'
target=root.parent/'CodexLauncher.exe'
img=Image.new('RGBA',(1024,1024));draw=ImageDraw.Draw(img)
def coords(p):return tuple(round(x*27.5) for x in p)
draw.rounded_rectangle((16,16,1008,1008),radius=270,fill='#15283D')
for color,direction in [('#51DFB6',1),('#78ABFF',-1)]:
    points=[(7,11),(12,11)]
    for i in range(101):
        t=i/100;points.append((12+13*t,11+15*(3*t*t-2*t*t*t)))
    points.append((29,26))
    for path in [points,[(25,21),(30,26),(25,31)]]:
        a=[coords((x,y if direction==1 else 37-y)) for x,y in path];draw.line(a,fill=color,width=95,joint='curve')
        for x,y in [a[0],a[-1]]:draw.ellipse((x-47,y-47,x+47,y+47),fill=color)
with tempfile.TemporaryDirectory(dir=root) as scratch:
    icon=Path(scratch)/'launcher.ico'
    candidate=Path(scratch)/target.name
    img.resize((256,256),Image.Resampling.LANCZOS).save(icon,sizes=[(s,s) for s in (16,20,24,32,40,48,64,128,256)])
    args=[str(framework/'csc.exe'),'/nologo','/target:winexe','/optimize+','/codepage:65001','/win32icon:'+str(icon),'/resource:Launcher.xaml,Launcher.xaml','/out:'+str(candidate),'/r:System.Xaml.dll','/r:System.Web.Extensions.dll']
    args.extend('/r:'+str(framework/'WPF'/(name+'.dll')) for name in ('PresentationCore','PresentationFramework','WindowsBase'))
    subprocess.run([*args,'Launcher.cs'],cwd=root,check=True)
    subprocess.run([str(candidate),'--selftest'],check=True,timeout=45)
    os.replace(candidate,target)
