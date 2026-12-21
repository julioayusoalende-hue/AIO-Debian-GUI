"""Access only browser encryption keys through the user's Secret Service.

Never copy or replace the login keyring, or inspect unrelated credentials.
Calls run in the backup worker, after the user explicitly selects passwords.
"""
import base64

BUS = "org.freedesktop.secrets"
SERVICE = "org.freedesktop.Secret.Service"
ITEM = "org.freedesktop.Secret.Item"
ROOT = "/org/freedesktop/secrets"
SCHEMAS = {"chrome_libsecret_os_crypt_password_v2", "chrome_libsecret_os_crypt_password"}


def validate(records, application):
    if not isinstance(records, list) or len(records) > 8:
        raise ValueError("Claves del navegador no válidas.")
    seen = set()
    for record in records:
        if not isinstance(record, dict) or set(record) != {"attributes", "value"}:
            raise ValueError("Clave del navegador no válida.")
        attrs = record["attributes"]
        if (not isinstance(attrs, dict) or attrs.get("application") != application
                or attrs.get("xdg:schema") not in SCHEMAS
                or any(not isinstance(k, str) or not isinstance(v, str)
                       or len(k) > 256 or len(v) > 1024 for k, v in attrs.items())):
            raise ValueError("La clave no pertenece al navegador seleccionado.")
        key = tuple(sorted(attrs.items()))
        if key in seen:
            raise ValueError("Clave del navegador duplicada.")
        seen.add(key)
        if not isinstance(record["value"], str):
            raise ValueError("Clave del navegador no válida.")
        value = base64.b64decode(record["value"], validate=True)
        if not value or len(value) > 4096:
            raise ValueError("Clave del navegador no válida.")
    return records


class SecretService:
    def __init__(self):
        from gi.repository import Gio, GLib
        self.Gio, self.GLib = Gio, GLib
        self.connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.session = None

    def call(self, path, interface, method, signature=None, args=()):
        try:
            return self.connection.call_sync(
                BUS, path, interface, method,
                self.GLib.Variant(signature, args) if signature else None,
                None, self.Gio.DBusCallFlags.NONE, 30000, None,
            ).unpack()
        except self.GLib.Error as exc:
            raise ValueError("No se pudo acceder al llavero Secret Service. Desbloquéalo e inténtalo de nuevo.") from exc

    def __enter__(self):
        _, self.session = self.call(ROOT, SERVICE, "OpenSession", "(sv)",
                                    ("plain", self.GLib.Variant("s", "")))
        return self

    def __exit__(self, *_args):
        if self.session:
            try:
                self.call(self.session, "org.freedesktop.Secret.Session", "Close")
            except self.GLib.Error:
                pass

    def find(self, application):
        unlocked, locked = self.call(ROOT, SERVICE, "SearchItems", "(a{ss})",
                                      ({"application": application},))
        if locked:
            raise ValueError("Desbloquea el llavero de contraseñas de la sesión y vuelve a intentarlo.")
        result = []
        for path in unlocked:
            props, = self.call(path, "org.freedesktop.DBus.Properties", "GetAll", "(s)", (ITEM,))
            attrs = props.get("Attributes", {})
            if attrs.get("xdg:schema") in SCHEMAS:
                result.append((path, attrs))
        return result

    def export(self, application):
        records = []
        for path, attrs in self.find(application):
            secret, = self.call(path, ITEM, "GetSecret", "(o)", (self.session,))
            records.append({"attributes": attrs,
                            "value": base64.b64encode(bytes(secret[2])).decode("ascii")})
        return validate(records, application)

    def import_keys(self, application, records):
        validate(records, application)
        existing = {tuple(sorted(attrs.items())): path for path, attrs in self.find(application)}
        collection, = self.call(ROOT, SERVICE, "ReadAlias", "(s)", ("default",))
        if collection == "/":
            raise ValueError("Crea y desbloquea un llavero predeterminado antes de restaurar contraseñas.")
        for record in records:
            secret = (self.session, b"", base64.b64decode(record["value"], validate=True), "text/plain")
            path = existing.get(tuple(sorted(record["attributes"].items())))
            if path:
                self.call(path, ITEM, "SetSecret", "((oayays))", (secret,))
            else:
                props = {
                    ITEM + ".Label": self.GLib.Variant("s", application + " Safe Storage"),
                    ITEM + ".Attributes": self.GLib.Variant("a{ss}", record["attributes"]),
                }
                _, prompt = self.call(collection, "org.freedesktop.Secret.Collection", "CreateItem",
                                      "(a{sv}(oayays)b)", (props, secret, True))
                if prompt != "/":
                    raise ValueError("Desbloquea el llavero predeterminado y vuelve a intentarlo.")

    def remove_keys(self, application, records):
        """Remove only keys newly created by a failed restore."""
        wanted = {tuple(sorted(item["attributes"].items())) for item in records}
        for path, attrs in self.find(application):
            if tuple(sorted(attrs.items())) in wanted:
                prompt, = self.call(path, ITEM, "Delete")
                if prompt != "/":
                    raise ValueError("No se pudo revertir la clave del navegador en el llavero.")
