#!/usr/bin/env python3
"""Real Calamares / GNOME install and recovery on one blank disposable disk."""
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
        names={"/guest.sh":"calamares-guest.sh","/installed.sh":"install-guest.sh","/recovery.sh":"recovery-guest.sh","/gui.py":"recovery-gui-lab.py"}
        if self.path == "/extension.deb":
            payload=Path("candidate/ayusos-control-center_2.0.1_all.deb").read_bytes()
        elif self.path in names:
            payload=(root/names[self.path]).read_bytes()
        else:self.send_error(404);return
        self.send_response(200);self.end_headers();self.wfile.write(payload)
    def do_POST(self):
        m=re.fullmatch(r"/(result|installed|recover|diagnostic|live-recovery|live-empty|liveverify|notifier-ready|notifier-candidate|notifier-remind|notifier-cancel|notifier-done)/(\d{1,3})",self.path)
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
             "-drive",f"file={disk},format=qcow2,if=virtio","-netdev","user,id=n0","-device","virtio-net-pci,netdev=n0",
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
    def hover(self,x,y,w,h):
        self.qmp("input-send-event",{"events":[{"type":"abs","data":{"axis":"x","value":round(x*32767/(w-1))}},{"type":"abs","data":{"axis":"y","value":round(y*32767/(h-1))}}]})
        time.sleep(.3)
    def point(self,x,y,w,h):
        self.hover(x,y,w,h)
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
    vm=VM("calamares",True)
    vm.wait_text("boot",r"AyusOS",tries=18);vm.key("ret");time.sleep(45)
    vm.submit_guest("curl -fs http://10.0.2.2:8765/guest.sh -o /tmp/lab.sh && bash /tmp/lab.sh "+mode)
    vm.wait_result("result")
    vm.wait_text("welcome",r"Primeros pasos|bienvenida|Welcome|Instalador de AyusOS Linux",tries=30)
    vm.click("next-welcome",r"Siguiente|Next")
    vm.wait_text("locale",r"Regi.n|Region:|Zone:|Zona:|zona horaria",tries=12)
    vm.wait_text("locale-madrid",r"Madrid",tries=12)
    vm.click("next-locale",r"Siguiente|Next")
    vm.wait_text("keyboard",r"Tipo de teclado|Cambiar teclado|Keyboard model|Modelo de teclado|Keyboard layout|Distribuci.n|Default keyboard|Variante",tries=12)
    vm.click("next-keyboard",r"Siguiente|Next")
    vm.wait_text("partition",r"Borrar disco|Eliminar disco|Erase disk|Select storage device|Dispositivo de almacenamiento|/dev/vda",tries=12)
    # The only writable disk is the newly created 40G qcow2. Never target a
    # host block device. Select automatic erase, default Btrfs.
    vm.click("erase-blank",r"Borrar|Eliminar|Erase",choice="center")
    vm.wait_text("partition-selected",r"Encrypt system|Cifrar sistema|No swap|Sin intercambio|EFI system|Sistema EFI|Registro de arranque principal|MBR.*vda",tries=12)
    vm.click("next-partition",r"Siguiente|Next")
    vm.wait_text("users",r"nombre|What is your name|full name|computer|equipo|contrase.a",tries=12)
    vm.type("ayuslab");vm.key("tab");vm.key("ctrl-a");vm.type("ayuslab");vm.key("tab");vm.key("ctrl-a");vm.type("ayuslab");vm.key("tab")
    vm.type("ayuslab2026");vm.key("tab");vm.type("ayuslab2026")
    vm.click("next-users",r"Siguiente|Next")
    vm.wait_text("summary",r"Resumen|Summary",tries=12)
    vm.wait_text("summary-plan",r"partition|partici.n|[Bb]trfs|[Dd]isco|[Dd]isk",tries=12)
    # In the previous capture the sidebar word "Instalar" was mistaken
    # for the actual enabled navigation button (x=630,y=480 in 800x500).
    # Read the rendered summary, confirm the only blank disposable disk,
    # and target its actual lower-right navigation control.
    summary,png=vm.wait_text("summary-confirm-plan",r"Instalar AyusOS en una nueva partici.n btrfs|Install AyusOS.*btrfs",tries=12)
    assert "/dev/vda" in summary
    assert re.search(r"Europe/Madrid",summary)
    assert re.search(r"teclado.*Spanish|teclado.*espa.ol|keyboard layout.*Spanish",summary,re.I),summary
    # The BIOS summary is shorter than UEFI by ~10px. Locate actual
    # footer labels and click BETWEEN Atrás and Cancelar, not fixed y.
    w,h=map(int,subprocess.check_output(["identify","-format","%w %h",str(png)],text=True).split())
    tsv=subprocess.check_output(["tesseract",str(png),"stdout","-l","spa+eng","--psm","11","tsv"],text=True,stderr=subprocess.DEVNULL)
    anchors={}
    for line in tsv.splitlines()[1:]:
        cols=line.split("\t")
        if len(cols)<12:continue
        x,y,bw,bh=map(int,cols[6:10])
        word=cols[11].casefold()
        if y>h*.75 and x>w*.5:
            if word in ("atrás","atras","back"):anchors["left"]=(x+bw//2,y+bh//2)
            if word in ("cancelar","cancel"):anchors["right"]=(x+bw//2,y+bh//2)
    assert set(anchors)=={"left","right"},anchors
    lx,ly=anchors["left"];rx,ry=anchors["right"]
    assert rx>lx and abs(ry-ly)<h*.05,anchors
    vm.point((lx+rx)//2,(ly+ry)//2,w,h)
    vm.wait_text("confirm",r"seguro|confirmar|sure|permanente|permanent|proceder|continuar|irreversible|deshacer|undo",tries=12)
    # Calamares 3.3.14 uses its first/accept button as the default in
    # the explicit installation confirmation dialog. Only the test disk
    # is attached; pressing Enter here confirms the displayed plan.
    vm.key("ret")
    v,p=vm.wait_text("installation-finished",r"Hemos terminado|Todo listo|All done|Instalaci.n (completada|finalizada)|Installation complete|Reiniciar ahora|Restart now",tries=240)
    print("REAL_CALAMARES_INSTALL_UI_FINISHED:"+mode,flush=True)
    vm.key("ret")
    for _ in range(10):
        if vm.proc.poll() is not None:break
        time.sleep(2)
    if vm.proc.poll() is None:
        vm.terminal();vm.type("sudo systemctl poweroff");vm.key("ret")
    vm.exit_clean();vm.close();vm=None
    vm=VM("installed",False);login(vm)
    vm.submit_guest("curl -fs http://10.0.2.2:8765/installed.sh -o /tmp/lab.sh && bash /tmp/lab.sh "+mode+" notifier-ready")
    vm.wait_result("notifier-ready")
    vm.terminal();vm.type("sudo systemctl reboot");vm.key("ret");time.sleep(3)
    if vm.proc.poll() is None:
        v,p=vm.capture("reboot-password")
        if re.search(r"password|contrase.a",v,re.I):vm.type("ayuslab2026");vm.key("ret")
    vm.exit_clean();vm.close();vm=None
    vm=VM("notifier",False);login(vm)
    vm.submit_guest("curl -fs http://10.0.2.2:8765/installed.sh -o /tmp/lab.sh && bash /tmp/lab.sh "+mode+" notifier-candidate")
    vm.wait_result("notifier-candidate")
    def probe(phase):
        vm.submit_guest("curl -fs http://10.0.2.2:8765/installed.sh -o /tmp/lab.sh && bash /tmp/lab.sh "+mode+" "+phase)
        vm.wait_result(phase)
    def offer(label,later=False):
        # GNOME expands banner actions on hover. Clicking its body activates
        # the default action instead. Read coordinates only from the buttons.
        v,p=vm.capture(label+"-desktop")
        w,h=map(int,subprocess.check_output(["identify","-format","%w %h",str(p)],text=True).split())
        for i in range(5):
            vm.hover(w//2,90,w,h)
            time.sleep(1)
            v,p=vm.capture(label+"-buttons-"+str(i))
            crop=results/(label+"-actions.png")
            subprocess.run(["convert",str(p),"-crop",f"{min(w,600)}x230+{max(0,w//2-300)}+0","+repage","-resize","200%",str(crop)],check=True)
            tsv=subprocess.check_output(["tesseract",str(crop),"stdout","-l","spa+eng","--psm","11","tsv"],text=True,stderr=subprocess.DEVNULL)
            hits={}
            for line in tsv.splitlines()[1:]:
                row=line.split("\t")
                if len(row)<12:continue
                x,y,width,height=map(int,row[6:10])
                if y<220:continue
                for word in ("Instalar","tarde"):
                    if re.fullmatch(word,row[11],re.I):
                        hits[word]=(max(0,w//2-300)+(x+width//2)//2,(y+height//2)//2)
            if len(hits)==2:
                print("REAL_BUTTONS",hits,flush=True)
                vm.point(*hits["tarde" if later else "Instalar"],w,h)
                time.sleep(2)
                return
            if i==1:vm.point(w//2,13,w,h)
            vm.hover(50,220,w,h)
        raise RuntimeError("GNOME actions not visible")
    def confirm(label,accept):
        auth=r"Se necesita autenticaci.n|Authentication is needed|Autenticaci.n requerida|Authentication required"
        prompt=r"Instalar esta actualizaci.n|instant.nea de Timeshift"
        v,p=vm.wait_text(label+"-polkit",auth+"|"+prompt,tries=22)
        if re.search(auth,v,re.I):
            assert re.search("actualizar|AyusOS",v,re.I),v
            vm.type("ayuslab2026");vm.key("ret")
        vm.wait_text(label+"-prompt",prompt,tries=40)
        vm.type("s" if accept else "n");vm.key("ret")
        vm.wait_text(label+"-result",r"AyusOS 2\.0\.1 se ha instalado" if accept else r"Actualizaci.n cancelada",tries=90 if accept else 6)
        vm.key("ret");time.sleep(2)
    offer("later",True)
    probe("notifier-remind")
    offer("cancel")
    confirm("cancel",False)
    probe("notifier-cancel")
    offer("install")
    confirm("install",True)
    vm.submit_guest("curl -fs http://10.0.2.2:8765/installed.sh -o /tmp/lab.sh && bash /tmp/lab.sh "+mode+" notifier-done")
    vm.wait_result("notifier-done")
    print("AYUSOS_REAL_GNOME_NOTIFICATION_INSTALL_PASS",flush=True)

finally:
    if vm:vm.close()
    server.shutdown()
    disk.unlink(missing_ok=True)
    second.unlink(missing_ok=True)
    qmp_path.unlink(missing_ok=True)
