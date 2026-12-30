#!/usr/bin/env python3
"""Real Calamares 2.0.1 and appearance update on a disposable disk."""
import argparse
import http.server
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
import threading
import time

arg=argparse.ArgumentParser()
arg.add_argument("iso",type=Path)
arg.add_argument("firmware",choices=["bios","uefi"])
arg.add_argument("results",type=Path)
args=arg.parse_args()
results=args.results.resolve();results.mkdir(parents=True,exist_ok=True)
root=Path(__file__).resolve().parent
mode=args.firmware
disk=results/"blank.qcow2"
second=results/"second-blank.qcow2"
qmp_path=results/"qmp.sock"
assert Path("/dev/kvm").exists() and args.iso.is_file()
subprocess.run(["qemu-img","create","-f","qcow2",str(disk),"40G"],check=True)
subprocess.run(["qemu-img","create","-f","qcow2",str(second),"16G"],check=True)

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        names={"/guest.sh":"calamares-guest.sh","/installed.sh":"install-guest.sh","/recovery.sh":"recovery-guest.sh","/gui.py":"recovery-gui-lab.py","/wallpaper.sh":"wallpaper-guest.sh","/wallpaper-deb":"candidate.deb","/manifest.json":"manifest.json","/wallpaper-ui.py":"wallpaper-ui.py","/native-guest.sh":"native-live-guest.sh","/native-ui.py":"native-live-ui.py"}
        if self.path in ("/gallery-clicked","/appearance-clicked","/native-clicked"):
            if not (results/self.path.removeprefix("/")).exists():self.send_error(404);return
            self.send_response(200);self.end_headers();self.wfile.write(b"ok");return
        if self.path in names:
            payload=(root/names[self.path]).read_bytes()
        else:self.send_error(404);return
        self.send_response(200);self.end_headers();self.wfile.write(payload)
    def do_POST(self):
        m=re.fullmatch(r"/(result|installed|recover|diagnostic|live-recovery|live-empty|liveverify|writer|calc|wallpaper|gallery-ready|native-ready|native-thumb|native-result)/(\d{1,3})",self.path)
        n=int(self.headers.get("Content-Length","0"))
        if not m or not 0<n<=5_000_000:self.send_error(400);return
        key=m[1]
        (results/(key+".log")).write_bytes(self.rfile.read(n))
        temp=results/(key+".tmp");temp.write_text(m[2]);temp.replace(results/(key+".exit"))
        self.send_response(200);self.end_headers();self.wfile.write(b"ok")

server=http.server.ThreadingHTTPServer(("127.0.0.1",8765),Handler)
threading.Thread(target=server.serve_forever,daemon=True).start()

class VM:
    def __init__(self,phase,cdrom):
        self.phase=phase
        self.spanish=True
        qmp_path.unlink(missing_ok=True)
        cmd=["qemu-system-x86_64","-enable-kvm","-machine","q35","-cpu","host","-smp","4","-m","4096",
             "-netdev","user,id=n0","-device","virtio-net-pci,netdev=n0",
             "-vga","virtio","-device","qemu-xhci","-device","usb-tablet","-display","none","-qmp",f"unix:{qmp_path},server=on,wait=off",
             "-serial",f"file:{results/(phase+'-serial.log')}","-no-reboot"]
        if phase in {"recovery-empty","recovery-live","liveverify"}:
            cmd+=["-drive",f"file={second},format=qcow2,if=virtio"]
        cmd+=(["-cdrom",str(args.iso.resolve()),"-boot","d"] if cdrom else ["-boot","c"])
        if mode=="uefi":
            code=Path("/usr/share/OVMF/OVMF_CODE_4M.fd")
            vars=Path("/usr/share/OVMF/OVMF_VARS_4M.fd")
            assert code.is_file() and vars.is_file()
            if cdrom:shutil.copyfile(vars,results/"OVMF_VARS.fd")
            cmd+=["-drive",f"if=pflash,format=raw,readonly=on,file={code}","-drive",f"if=pflash,format=raw,file={results/'OVMF_VARS.fd'}"]
        # The hosted runner can reset the KVM device ACL after the previous
        # QEMU process exits. Re-grant only this unprivileged CI account.
        subprocess.run(["sudo","setfacl","-m",f"u:{__import__('os').getuid()}:rw","/dev/kvm"],check=True)
        self.log=(results/(phase+"-qemu.log")).open("w")
        self.proc=subprocess.Popen(cmd,stdout=self.log,stderr=subprocess.STDOUT)
        for _ in range(60):
            if self.proc.poll() is not None:
                self.log.flush()
                raise RuntimeError("QEMU failed: "+(results/(phase+"-qemu.log")).read_text())
            self.socket=socket.socket(socket.AF_UNIX);self.socket.settimeout(30)
            try:
                self.socket.connect(str(qmp_path));break
            except (FileNotFoundError,ConnectionRefusedError):
                self.socket.close();time.sleep(1)
        else:raise RuntimeError("QMP socket not ready")
        self.stream=self.socket.makefile("rwb",buffering=0)
        assert "QMP" in json.loads(self.stream.readline())
        self.qmp("qmp_capabilities")
    def qmp(self,name,arguments=None):
        data={"execute":name}
        if arguments is not None:data["arguments"]=arguments
        self.stream.write(json.dumps(data).encode()+b"\n")
        while True:
            result=json.loads(self.stream.readline())
            if "error" in result:raise RuntimeError(result["error"])
            if "return" in result:return result["return"]
    def key(self,combo):
        self.qmp("human-monitor-command",{"command-line":"sendkey "+combo+" 80"})
        time.sleep(.14)
    def type(self,text,spanish=None):
        if spanish is None:spanish=self.spanish
        mapping={"/":"shift-7",":":"shift-dot","-":"slash","&":"shift-6",".":"dot"," ":"spc"} if spanish else {"/":"slash",":":"shift-semicolon","-":"minus","&":"shift-7",".":"dot"," ":"spc"}
        for ch in text:
            if ch.isascii() and ch.isalnum():self.key(("shift-" if ch.isupper() else "")+ch.lower())
            elif ch in mapping:self.key(mapping[ch])
            else:raise ValueError(ch)
    def capture(self,name):
        prefix=results/(self.phase+"-"+name)
        ppm=prefix.with_suffix(".ppm");png=prefix.with_suffix(".png")
        self.qmp("screendump",{"filename":str(ppm)})
        subprocess.run(["convert",str(ppm),str(png)],check=True);ppm.unlink()
        value=subprocess.check_output(["tesseract",str(png),"stdout","-l","spa+eng","--psm","11"],text=True,stderr=subprocess.DEVNULL)
        prefix.with_suffix(".txt").write_text(value)
        print(name,value,flush=True)
        return value,png
    def wait_text(self,name,pattern,tries=30):
        for i in range(tries):
            value,png=self.capture(f"{name}-{i:02}")
            if re.search(pattern,value,re.I):return value,png
            time.sleep(5)
        raise RuntimeError("No visible expected text: "+pattern)
    def click(self,name,pattern,choice="bottom"):
        value,png=self.wait_text(name,pattern,tries=10)
        tsv=subprocess.check_output(["tesseract",str(png),"stdout","-l","spa+eng","--psm","11","tsv"],text=True,stderr=subprocess.DEVNULL)
        hits=[]
        for line in tsv.splitlines()[1:]:
            p=line.split("\t")
            if len(p)>=12 and re.fullmatch(pattern,p[11],re.I):
                x,y,w,h=map(int,p[6:10]);hits.append((x+w//2,y+h//2))
        if not hits:raise RuntimeError("No OCR word for "+pattern)
        w,h=map(int,subprocess.check_output(["identify","-format","%w %h",str(png)],text=True).split())
        if choice=="center":x,y=min(hits,key=lambda p:(p[0]<w*0.30,abs(p[1]-h/2)))
        else:x,y=max(hits,key=lambda p:(p[1],p[0]))
        self.point(x,y,w,h)
    def point(self,x,y,w,h):
        self.qmp("input-send-event",{"events":[{"type":"abs","data":{"axis":"x","value":round(x*32767/(w-1))}},{"type":"abs","data":{"axis":"y","value":round(y*32767/(h-1))}}]})
        time.sleep(.3)
        for down in (True,False):
            self.qmp("input-send-event",{"events":[{"type":"btn","data":{"button":"left","down":down}}]})
            time.sleep(.15)
    def terminal(self):
        for i in range(10):
            # Clear GNOME overview/search before launching. The terminal may
            # otherwise be visible but keyboard input remain in Shell search.
            self.key("esc");time.sleep(1)
            self.key("alt-f2");time.sleep(2)
            v,p=self.capture(f"run-{i:02}")
            crop=results/(self.phase+f"-run-{i:02}-crop.png")
            subprocess.run(["convert",str(p),"-gravity","center","-crop","60%x45%+0+0","+repage","-resize","220%","-colorspace","gray","-auto-level",str(crop)],check=True)
            small=subprocess.check_output(["tesseract",str(crop),"stdout","-l","spa+eng","--psm","6"],text=True,stderr=subprocess.DEVNULL)
            print("RUN_DIALOG_CROP",small,flush=True)
            if not re.search(r"Ejecutar|[Cc]omando|Run (a |an )?[Cc]ommand",v+"\n"+small,re.I):
                time.sleep(5);continue
            self.type("gnome-terminal");self.key("ret");time.sleep(5)
            v,p=self.capture(f"terminal-{i:02}")
            if not re.search(r"(?:user|ayuslab)@",v,re.I):
                # A visible gnome/terminal means the US physical map was
                # active at that moment. Adapt the fixture's keystrokes, not
                # the user's configured layout.
                if re.search(r"gnome/terminal",v,re.I):
                    self.spanish=False
                    print("FIXTURE_KEYMAP_US",flush=True)
                elif re.search(r"gnome[/.-]terminal|Comando no encontrado|Command not found",v,re.I):
                    self.spanish=not self.spanish
                continue
            # Explicitly focus the shell's prompt, not the GNOME overview.
            self.click("terminal-prompt",r".*(?:user|ayuslab)@.*",choice="bottom")
            self.key("ctrl-l");time.sleep(1)
            v,p=self.capture("terminal-focused")
            if re.search(r"(?:user|ayuslab)@",v,re.I):return
        raise RuntimeError("GNOME terminal prompt not focused")
    def submit_guest(self,command):
        for i in range(3):
            self.terminal()
            self.type(command)
            # Verify command actually entered a terminal BEFORE sending Enter.
            v,p=self.capture(f"guest-command-{i:02}")
            if re.search(r"(?:user|ayuslab)@",v,re.I) and re.search(r"curl|lab\.sh",v,re.I):
                self.key("ret");return
            self.key("esc")
        raise RuntimeError("Guest command not entered in terminal")
    def wait_result(self,key,tries=120):
        for i in range(tries):
            if (results/(key+".exit")).exists():break
            if key in ("native-ready","native-thumb") and (results/"native-result.exit").exists():
                raise RuntimeError("Guest exited before native action: "+(results/"native-result.log").read_text())
            if key=="gallery-ready" and (results/"wallpaper.exit").exists():
                raise RuntimeError("Guest exited before opening gallery: "+(results/"wallpaper.log").read_text())
            if key=="live-recovery" and i%2==0:
                v,p=self.capture(f"{key}-progress-{i:02}")
                # Real Polkit agent, using a password created only for this
                # disposable Live account. Never change authentication policy.
                if re.search(r"Autent.cate|Autenticaci.n requerida|Se requiere autenticaci.n|Authentication required|Contrase.a.*administrador",v,re.I):
                    self.type("ayuslab2026");self.key("ret");time.sleep(3)
            elif i%12==0:self.capture(f"{key}-progress-{i:02}")
            assert self.proc.poll() is None
            time.sleep(5)
        else:raise RuntimeError("No guest result: "+key)
        print((results/(key+".log")).read_text(),flush=True)
        assert (results/(key+".exit")).read_text()=="0"
    def exit_clean(self):
        for i in range(60):
            if self.proc.poll() is not None:return
            time.sleep(2)
        raise RuntimeError("Guest did not shut down cleanly")
    def close(self):
        try:self.socket.close()
        except OSError:pass
        if self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait()
        self.log.close()

def login(vm):
    time.sleep(35)
    for i in range(3):
        v,p=vm.capture(f"login-{i:02}")
        if re.search(r"Lugares|Actividades|Activities|Bienvenida|Bienvenido|Welcome",v,re.I) and not re.search(r"No est. en la lista",v,re.I):
            break
        if not re.search(r"ayuslab",v,re.I):
            time.sleep(10);continue
        if re.search(r"No est. en la lista|Not listed",v,re.I):
            vm.click("select-user",r"ayuslab",choice="center");time.sleep(3)
        v,p=vm.capture("password")
        # A visible GDM account name after selection identifies the password
        # form. Its small placeholder was missed by OCR. The actual capture
        # has the focused field at (400,306) in an 800x500 image.
        assert re.search(r"ayuslab",v,re.I) and not re.search(r"No est. en la lista|Not listed",v,re.I),v
        w,h=map(int,subprocess.check_output(["identify","-format","%w %h",str(p)],text=True).split())
        assert abs(w/h-1.6)<.08,(w,h)
        vm.point(round(w*.5),round(h*.612),w,h)
        vm.type("ayuslab2026");vm.key("ret")
        time.sleep(25)
        v,p=vm.capture("first-desktop")
        if re.search(r"Lugares|Actividades|Activities|Bienvenida|Bienvenido|Welcome",v,re.I) and not re.search(r"No est. en la lista",v,re.I):
            break
        if re.search(r"incorrect|err.ne|fallido|failed",v,re.I):
            raise RuntimeError("GDM authentication failed for fixture account")
    else:raise RuntimeError("GDM session not established")
    print("REAL_GDM_SESSION:"+vm.phase,flush=True)
    time.sleep(8)
    v,p=vm.capture("first-desktop")
    if re.search(r"Bienvenida|Bienvenido|Configuraci.n inicial|Welcome",v,re.I) and re.search(r"Omitir|Saltar|Skip",v,re.I):
        vm.click("skip-onboarding",r"Omitir|Saltar|Skip")
        time.sleep(10)

vm=None
try:
    vm=VM("native-live",True)
    vm.wait_text("boot",r"AyusOS",tries=18);vm.key("ret");time.sleep(45)
    vm.submit_guest("curl -fs http://10.0.2.2:8765/native-guest.sh -o /tmp/lab.sh && bash /tmp/lab.sh")
    vm.wait_result("native-ready",tries=120)
    # Bring the actual native Settings window forward and maximize for
    # alignment between accessible screen bounds and physical QMP coordinates.
    vm.wait_text("settings-window",r"Apariencia|Appearance",tries=20)
    vm.key("alt-f10");time.sleep(2)
    value,png=vm.wait_text("native-appearance-sidebar",r"Apariencia|Appearance",tries=12)
    tsv=subprocess.check_output(["tesseract",str(png),"stdout","-l","spa+eng","--psm","11","tsv"],text=True,stderr=subprocess.DEVNULL)
    hits=[]
    for line in tsv.splitlines()[1:]:
        c=line.split("\t")
        if len(c)>=12 and re.fullmatch(r"Apariencia|Appearance",c[11],re.I):
            x,y,w,h=map(int,c[6:10]);hits.append((x+w//2,y+h//2))
    assert hits,"native Appearance sidebar OCR"
    sw,sh=map(int,subprocess.check_output(["identify","-format","%w %h",str(png)],text=True).split())
    x,y=min(hits,key=lambda p:p[0]);vm.point(x,y,sw,sh)
    (results/"appearance-clicked").write_text("physical appearance clicked")
    vm.wait_result("native-thumb",tries=90)
    rect=json.loads((results/"native-thumb.log").read_text())
    assert "Quietud de Jade" in rect["name"] and rect["w"]>0 and rect["h"]>0,rect
    value,png=vm.capture("native-quietud-before-click")
    sw,sh=map(int,subprocess.check_output(["identify","-format","%w %h",str(png)],text=True).split())
    x=rect["x"]+rect["w"]//2;y=rect["y"]+rect["h"]//2
    assert 0<=x<sw and 0<=y<sh,(rect,sw,sh)
    vm.point(x,y,sw,sh)
    (results/"native-clicked").write_text("physical thumbnail clicked")
    vm.wait_result("native-result",tries=60)
    assert "GNOME_NATIVE_XML_QUIETUD_PAIR_PHYSICAL_SELECTION_PASS" in (results/"native-result.log").read_text()
    vm.capture("native-quietud-after-click")
    print("GNOME_NATIVE_XML_QUIETUD_PAIR_PHYSICAL_SELECTION_PASS",flush=True)
finally:
    if vm is not None:vm.close()
    server.shutdown()
    disk.unlink(missing_ok=True);second.unlink(missing_ok=True)
