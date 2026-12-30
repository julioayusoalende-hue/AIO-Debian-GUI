#!/usr/bin/env python3
"""Exercise the actual installed GTK3 AiO window via AT-SPI."""
import subprocess,time,unicodedata,gi
gi.require_version("Atspi","2.0")
from gi.repository import Atspi
Atspi.init()
pairs={
"Blasón de Ayuso":"blason-ayuso",
"El templario de Ayuso":"templario",
"Madrid · Gran Vía":"madrid-gran-via",
"Pulso de Terminal":"pulso-de-terminal",
"Teide de Obsidiana":"teide-de-obsidiana",
"Quietud de Jade":"quietud-de-jade"}
def normalized(s):
    return unicodedata.normalize("NFC",s or "")
def tree(app_names=("aio-debian-gui",)):
    # Only traverse the actual app, breadth-first so a large maintenance page
    # cannot prevent visiting siblings. Skip individually failing accessibles.
    from collections import deque
    root=Atspi.get_desktop(0)
    apps=[]
    for i in range(root.get_child_count()):
        try:
            a=root.get_child_at_index(i)
            if a and any(name.casefold() in normalized(a.get_name()).casefold() for name in app_names):apps.append(a)
        except Exception:continue
    queue=deque((a,()) for a in apps)
    nodes=[]
    while queue and len(nodes)<20000:
        a,parents=queue.popleft()
        if a is None:continue
        try:name=normalized(a.get_name());role=a.get_role_name() or ""
        except Exception:continue
        nodes.append((a,name,role,parents))
        try: count=a.get_child_count()
        except Exception:continue
        for i in range(count):
            try:
                child=a.get_child_at_index(i)
                if child:queue.append((child,parents+(a,)))
            except Exception:continue
    return nodes
def get_setting(key, schema="org.gnome.desktop.background"):
    return subprocess.check_output(["gsettings","get",schema,key],text=True).strip().strip("'")
def do_action(a):
    try:
        act=a.get_action_iface()
        for i in range(act.get_n_actions()):
            name=(act.get_action_name(i) or "").lower()
            if name in ("click","activate","press","select") and act.do_action(i):
                print("ACTION",name,a.get_name(),flush=True)
                return True
    except Exception as exc:print("ACTION_INTERFACE",exc,flush=True)
    return False
def select_tab(a,parent):
    try:
        selection=parent.get_selection_iface()
        if selection and selection.select_child(a.get_index_in_parent()):
            print("TAB_SELECTION",a.get_name(),flush=True)
            return True
    except Exception as exc:print("TAB_SELECTION_INTERFACE",exc,flush=True)
    return do_action(a)

# Host already clicked Branding AyusOS in the actual GNOME window; no backend shortcut.
for i in range(30):
    nodes=tree()
    buttons={name:[x for x in nodes if x[1]==name+": Usar pareja claro/oscuro" and "button" in x[2]] for name in pairs}
    print("AIO_GALLERY_NAMES",[(n,r) for _,n,r,_ in nodes if n and ("pareja" in n or "Fondos de pantalla" in n or "Blasón" in n)],flush=True)
    if i in (0,10,29): print("AT_SPI_APP_NAMES",[(n,r) for _,n,r,_ in nodes if n][:400],flush=True)
    if all(buttons.values()):break
    time.sleep(2)
else:raise RuntimeError("Actual Branding gallery does not expose six pair buttons")
print("ACTUAL_AIO_BRANDING_SIX_PAIR_CARDS_PASS",flush=True)
scheme=get_setting("color-scheme","org.gnome.desktop.interface")
def expect(light,dark):
    for i in range(20):
        l=get_setting("picture-uri");d=get_setting("picture-uri-dark")
        print("CURRENT_URIS",l,d,flush=True)
        if (l,d)==(light,dark):return
        time.sleep(0.5)
    raise RuntimeError("Gallery action did not set expected URIs")
for name,slug in pairs.items():
    node=buttons[name][0][0]
    assert do_action(node),"pair button activation failed: "+name
    stem="file:///usr/share/backgrounds/ayusos/rolling-"+slug
    ext="png" if slug=="quietud-de-jade" else "jpg"
    expect(stem+"-claro."+ext,stem+"-oscuro."+ext)
assert get_setting("color-scheme","org.gnome.desktop.interface")==scheme
# Verify the existing fixed-variant action also works from the card.
name="Quietud de Jade"
nodes=tree()
fixed=[x for x in nodes if x[1]==name+": Oscuro · Usar este fondo" and "button" in x[2]]
assert fixed and do_action(fixed[0][0])
stem="file:///usr/share/backgrounds/ayusos/rolling-quietud-de-jade"
expect(stem+"-oscuro.png",stem+"-oscuro.png")
assert do_action(buttons[name][0][0])
expect(stem+"-claro.png",stem+"-oscuro.png")
assert get_setting("color-scheme","org.gnome.desktop.interface")==scheme
print("AIO_GUI_ALL_SIX_PAIRS_AND_FIXED_VARIANT_PASS",flush=True)

# GNOME chooses the pair via the actual native background keys. Changing the
# color scheme must not overwrite either URI; verify both in the real session.
for chosen in ("default","prefer-dark"):
    subprocess.run(["gsettings","set","org.gnome.desktop.interface","color-scheme",chosen],check=True)
    assert get_setting("color-scheme","org.gnome.desktop.interface")==chosen
    expect(stem+"-claro.png",stem+"-oscuro.png")
subprocess.run(["gsettings","set","org.gnome.desktop.interface","color-scheme",scheme],check=True)
print("GNOME_REAL_LIGHT_DARK_PAIR_PRESERVED_PASS",flush=True)

# Exercise GNOME's own wallpaper picker, not only AiO's direct settings action.
# Switch away first so a no-op cannot satisfy the native selection assertion.
old="file:///usr/share/backgrounds/ayusos/ayusos-pliegues-"
subprocess.run(["gsettings","set","org.gnome.desktop.background","picture-uri",old+"claro.jpg"],check=True)
subprocess.run(["gsettings","set","org.gnome.desktop.background","picture-uri-dark",old+"oscuro.jpg"],check=True)
import os
native=subprocess.Popen(["gnome-control-center","appearance"],env={**os.environ,"GTK_A11Y":"atspi","NO_AT_BRIDGE":"0"})
try:
    matched=[]
    # GNOME may reuse an already-open Settings instance on a different
    # panel and ignore the CLI argument. Navigate the actual accessible
    # sidebar rather than assuming the appearance panel is open.
    for _ in range(15):
        native_nodes=tree(("gnome-control-center","configuración","settings","control center"))
        matched=[x for x in native_nodes if "quietud de jade" in x[1].casefold()]
        if matched:break
        appearance=[x for x in native_nodes if x[1].casefold() in ("apariencia","appearance") and "button" in x[2]]
        if appearance and do_action(appearance[0][0]):
            print("ACTUAL_GNOME_APPEARANCE_PANEL_OPENED",flush=True)
            break
        time.sleep(2)
    for _ in range(30):
        native_nodes=tree(("gnome-control-center","configuración","settings","control center"))
        matched=[x for x in native_nodes if "quietud de jade" in x[1].casefold()]
        if matched:break
        time.sleep(2)
    if not matched:
        print("NATIVE_SETTINGS_NAMES",[(n,r) for _,n,r,_ in native_nodes if n][:400],flush=True)
        raise RuntimeError("GNOME native wallpaper picker did not expose Quietud de Jade")
    for node,name,role,parents in matched:
        print("NATIVE_QUIETUD_ITEM",name,role,flush=True)
        if do_action(node) or (parents and select_tab(node,parents[-1])):break
    else:raise RuntimeError("GNOME native wallpaper picker did not offer selection")
    expect(stem+"-claro.png",stem+"-oscuro.png")
    print("GNOME_NATIVE_XML_QUIETUD_PAIR_SELECTION_PASS",flush=True)
finally:
    if native.poll() is None:native.terminate()
