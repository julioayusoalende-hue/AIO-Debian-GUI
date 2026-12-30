#!/usr/bin/env python3
"""Coordinates only from actual native GTK4 accessible label; host does physical clicks."""
import os,subprocess,time,json,urllib.request,urllib.error,gi
from collections import deque
gi.require_version('Atspi','2.0')
from gi.repository import Atspi
Atspi.init()
BASE='http://10.0.2.2:8765'
def send(path,value):
    with urllib.request.urlopen(urllib.request.Request(BASE+'/'+path,data=json.dumps(value).encode(),method='POST'),timeout=10) as r:assert r.status==200

def wait_marker(name):
    for _ in range(120):
        try:
            with urllib.request.urlopen(BASE+'/'+name,timeout=2) as r:
                if r.status==200:return
        except (urllib.error.URLError,TimeoutError):pass
        time.sleep(1)
    raise RuntimeError('host did not click '+name)

def find():
    root=Atspi.get_desktop(0);queue=deque();seen=[]
    for i in range(root.get_child_count()):
        try:
            a=root.get_child_at_index(i)
            if a and 'gnome-control-center' in (a.get_name() or '').casefold():queue.append(a)
        except Exception:pass
    while queue and len(seen)<15000:
        a=queue.popleft()
        try:
            name=a.get_name() or '';role=a.get_role_name() or ''
            seen.append((name,role))
            if 'quietud de jade' in name.casefold():return a,seen
            for i in range(a.get_child_count()):
                c=a.get_child_at_index(i)
                if c:queue.append(c)
        except Exception:pass
    return None,seen

def get(k,s='org.gnome.desktop.background'):
    return subprocess.check_output(['gsettings','get',s,k],text=True).strip().strip("'")
def set_(k,v,s='org.gnome.desktop.background'):
    subprocess.run(['gsettings','set',s,k,v],check=True)
old='file:///usr/share/backgrounds/ayusos/ayusos-pliegues-'
set_('picture-uri',old+'claro.jpg');set_('picture-uri-dark',old+'oscuro.jpg')
assert get('picture-uri')==old+'claro.jpg' and get('picture-uri-dark')==old+'oscuro.jpg'
proc=subprocess.Popen(['gnome-control-center','appearance'],env={**os.environ,'GTK_A11Y':'atspi','NO_AT_BRIDGE':'0'})
try:
    time.sleep(5);send('native-ready/0',{'app':'gnome-control-center'})
    wait_marker('appearance-clicked')
    item=None
    for _ in range(45):
        item,seen=find()
        if item:break
        time.sleep(1)
    if not item:
        print('NATIVE_NAMES',seen[:400],flush=True);raise RuntimeError('XML label not exposed by native Appearance')
    print('NATIVE_XML_LABEL',item.get_name(),item.get_role_name(),flush=True)
    component=item.get_component_iface()
    try:component.grab_focus()
    except Exception:pass
    try:component.scroll_to(Atspi.ScrollType.ANYWHERE)
    except Exception:pass
    time.sleep(2)
    assert get('picture-uri')==old+'claro.jpg' and get('picture-uri-dark')==old+'oscuro.jpg','focus alone unexpectedly selected item'
    rect=component.get_extents(Atspi.CoordType.SCREEN)
    print('NATIVE_XML_RECT',rect.x,rect.y,rect.width,rect.height,flush=True)
    send('native-thumb/0',dict(x=rect.x,y=rect.y,w=rect.width,h=rect.height,name=item.get_name()))
    wait_marker('native-clicked')
    expected='file:///usr/share/backgrounds/ayusos/rolling-quietud-de-jade-'
    for _ in range(20):
        current=(get('picture-uri'),get('picture-uri-dark'));print('NATIVE_URIS',current,flush=True)
        if current==(expected+'claro.png',expected+'oscuro.png'):break
        time.sleep(1)
    else:raise RuntimeError('native physical selection did not set pair')
    scheme=get('color-scheme','org.gnome.desktop.interface')
    for chosen in ('default','prefer-dark'):
        set_('color-scheme',chosen,'org.gnome.desktop.interface')
        assert get('picture-uri')==expected+'claro.png' and get('picture-uri-dark')==expected+'oscuro.png'
    set_('color-scheme',scheme,'org.gnome.desktop.interface')
    print('GNOME_NATIVE_XML_QUIETUD_PAIR_PHYSICAL_SELECTION_PASS',flush=True)
finally:
    if proc.poll() is None:proc.terminate()
