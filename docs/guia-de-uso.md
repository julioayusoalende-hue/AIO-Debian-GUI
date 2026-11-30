# Guía de uso de AiO Debian GUI

[← Volver a la página principal](../README.md)

## Copiar y restaurar repositorios APT

En **Backup**, pulsa **Copiar repositorios APT** y elige una carpeta la primera vez. AiO guarda `repositorios-apt.json` y recuerda la carpeta para **Restaurar repositorios APT**. Usa **Cambiar carpeta de copia** para elegir otra ubicación.

La copia incluye `/etc/apt/sources.list`, las fuentes `.list` y `.sources` de `/etc/apt/sources.list.d` y los llaveros de APT de `/etc/apt`. Las claves instaladas por paquetes en `/usr/share/keyrings` se recuperan reinstalando sus paquetes. Guarda la copia en una ubicación privada si tus fuentes contienen credenciales.

Las dos operaciones piden autorización de administrador. Al restaurar, AiO sustituye las fuentes actuales por las de la copia y conserva las claves adicionales. Después puedes renovar los índices desde **Configuración y mantenimiento**.

## Copiar y restaurar ajustes del escritorio

En **Backup**, usa **Copiar ajustes del escritorio** y **Restaurar ajustes del escritorio** desde tu sesión de GNOME o KDE Plasma. AiO guarda un ZIP por escritorio en la misma carpeta que las copias APT.

- **GNOME** guarda preferencias de GNOME Shell, favoritos del dock, atajos, ajustes de Mutter y las extensiones instaladas en tu cuenta. La posición de cada archivo en el escritorio depende de la extensión que lo gestione.
- **KDE Plasma** guarda paneles, lanzadores, disposición de widgets, atajos, apariencia y ajustes de KWin. Incluye los applets instalados en tu cuenta. Para aplicar la disposición, AiO detiene y reinicia el servicio de usuario de Plasma Shell.

Las extensiones y widgets instalados para todo el sistema se recuperan instalando sus paquetes. La restauración se ejecuta con los permisos de tu cuenta, muestra las versiones y complementa los archivos y ajustes existentes. Cierra sesión y vuelve a entrar para aplicar los cambios. Los paneles y widgets pueden quedar en posiciones distintas si cambian las pantallas.

AiO guarda la configuración previa en `$XDG_STATE_HOME/aio-debian-gui/desktop-backups/` (por defecto, bajo `~/.local/state`). Para volver a esa configuración, copia el ZIP a tu carpeta de copias con el nombre `escritorio-gnome.zip` o `escritorio-plasma.zip` y usa el botón de restauración.

## Programación y permisos

El paquete Debian incluye el asistente y el programador de mantenimiento del anfitrión.

Programar, pausar o eliminar un horario requiere autorización de administrador. Los temporizadores de systemd conservan sus horarios durante las actualizaciones. Si AiO recupera un horario existente, respeta si estaba activado o pausado.

Antes de cambiar kernel, Mesa, repositorios o controladores, haz una copia de seguridad y revisa las advertencias de la tarea. La vuelta de kernel y Mesa desde Backports no cambia por sí sola el kernel de arranque; NVIDIA puede quedar bloqueado cuando la compatibilidad no se pueda verificar. La opción de Polkit sin contraseña es opcional, está desactivada inicialmente y reduce la protección de la cuenta.


## Mantenimiento de Snap

Si `snapd` está instalado en el anfitrión, aparece **Actualizar aplicaciones Snap**, seleccionada en el mantenimiento estándar y disponible como tarea opcional del programador. Ejecuta `snap refresh` y no elimina revisiones antiguas. La limpieza de revisiones se hace por separado con **Eliminar revisiones antiguas de Snap**, en el apartado **Limpieza del sistema**: usa `snap remove --revision` y conserva la revisión activa y una revisión deshabilitada por aplicación para poder volver atrás. No borra datos, instantáneas ni archivos de la caché directamente, y no instala snapd. Si snapd se desinstala después de guardar un horario, la tarea se omite sin interrumpir las demás. Las programaciones existentes mantienen su selección de tareas.

## Actualizar AiO desde Salud del sistema

Abre **Salud del sistema** desde la tarjeta **Información del sistema**. El botón **Actualizar AiO** de la cabecera busca e instala únicamente la actualización de la aplicación; no ejecuta el mantenimiento completo ni actualiza el resto de paquetes. La tarjeta **Versión de AiO Debian GUI** también ofrece el mismo acceso cuando detecta una versión nueva.

La actualización usa el canal configurado en **Preferencias** (Estable o Testing) y el formato instalado (DEB, Flatpak o AppImage). En DEB se realiza mediante APT y el repositorio firmado del proyecto.

## Limpieza del sistema

En **Configuración y mantenimiento → Tareas**, el apartado **Limpieza del sistema** ofrece opciones independientes, todas desactivadas por defecto. Selecciona solo las que quieras ejecutar y pulsa **Ejecutar**; no es necesario activar el mantenimiento completo. El preset **Limpieza**, junto a Estándar, Completo y Solo Flatpak, selecciona todas las limpiezas disponibles sin actualizar paquetes ni comprobar reinicios.

- **Limpiar caché de APT**: elimina los `.deb` descargados en `/var/cache/apt/archives`. No desinstala paquetes y los archivos pueden volver a descargarse.
- **Vaciar papelera del usuario**: borra el contenido de `~/.local/share/Trash`. No toca archivos fuera de la papelera.
- **Eliminar miniaturas antiguas**: borra miniaturas de más de 7 días en `~/.cache/thumbnails`. Se regeneran al abrir los archivos.
- **Limpiar registros del sistema**: conserva los últimos 30 días del diario de systemd y elimina registros rotados más antiguos.
- **Eliminar Flatpak sin uso**: ejecuta `flatpak uninstall --unused` para el sistema y el usuario. No elimina aplicaciones instaladas.
- **Eliminar revisiones antiguas de Snap**: conserva la revisión activa y la última revisión deshabilitada de cada snap para permitir volver atrás.

Las tareas de papelera y miniaturas se ejecutan con los permisos de tu cuenta. AiO comprueba que las rutas resueltas permanecen dentro de tu directorio personal y no sigue enlaces que apunten fuera de él. Las tareas de limpieza no se incluyen en la programación automática.


## Extensiones recomendadas de GNOME

Cuando AiO detecta el paquete `gnome-shell`, el grupo **Aplicaciones y repositorios** muestra tareas individuales para instalar:

- AppIndicator y KStatusNotifierItem Support.
- Blur my Shell.
- Caffeine.
- Clipboard Indicator.
- Dash to Dock.
- Places Status Indicator.
- Tiling Shell.

AiO consulta `extensions.gnome.org` para comprobar que existe una versión compatible con el GNOME Shell instalado y llama a la API oficial `org.gnome.Shell.Extensions.InstallRemoteExtension`. GNOME Shell muestra un diálogo de confirmación, descarga la extensión, la instala, la carga y la activa sin reiniciar sesión. En escritorios distintos de GNOME estas tareas no se muestran.

## Copias del navegador web

En **Backup → Navegador web**, usa **Copiar datos del navegador** o **Restaurar datos del navegador**. Selecciona el perfil y los datos: marcadores, contraseñas o ambos. Se detectan los perfiles habituales de Chrome, Chromium, Brave y Firefox, incluidos sus directorios de Snap y Flatpak cuando sean accesibles desde AiO.

Cierra por completo el navegador, incluidas sus tareas en segundo plano, y mantenlo cerrado durante toda la operación. La restauración **sustituye los datos seleccionados** del perfil de destino, sin combinarlos con los actuales. Para recuperar una copia en una instalación nueva, abre el navegador una vez, ciérralo y selecciona el perfil que haya creado.

Las copias son archivos **GPG cifrados con AES-256**, protegidos con la contraseña que indiques (mínimo ocho caracteres; se recomienda una frase larga). Requieren `gnupg`. Guárdala: AiO no puede recuperar una contraseña de copia olvidada. Los archivos tienen permisos privados para tu usuario. No se guardan cookies, sesiones abiertas ni el llavero completo.

**Chrome, Chromium y Brave:** cuando seleccionas contraseñas, AiO incluye también la clave de cifrado del navegador obtenida mediante **Secret Service**. Desbloquea el llavero de la sesión antes de empezar. Al restaurar, se instala solo esa clave en el llavero predeterminado del usuario de destino; las credenciales de Wi-Fi y de otras aplicaciones no se sustituyen. Esto permite trasladar las contraseñas entre sesiones compatibles de Linux sin copiar todo el llavero. No se admite KWallet si no proporciona la interfaz Secret Service, ni claves inaccesibles a través de esta interfaz. En esos casos la operación de contraseñas se detiene con un aviso y puedes copiar o restaurar solo los marcadores.

La clave del navegador puede ser compartida por varios perfiles. Si cambiarla perjudicaría a otro perfil detectado con datos de contraseñas, AiO impide la operación: usa una instalación sin otros perfiles o restaura únicamente marcadores. La copia no convierte contraseñas entre navegadores; el navegador de origen y el de destino deben coincidir. Utiliza versiones compatibles, preferiblemente la misma versión o una más reciente en el destino.

**Firefox:** se conservan conjuntamente las contraseñas y su archivo de claves. Si usabas una contraseña principal de Firefox, sigue siendo necesaria después de restaurar. La copia de marcadores de Firefox incluye su historial, porque se almacenan en la misma base de datos.

Antes de restaurar, AiO crea una copia cifrada del estado anterior en la carpeta `recuperacion-navegador`, junto al archivo elegido, usando la misma contraseña de la operación. Puedes recuperarla desde **Restaurar datos del navegador**. Si una escritura falla, la app intenta reponer automáticamente los archivos y la clave anteriores y comunica si es necesaria una recuperación manual. Conserva esta copia hasta comprobar los datos en el navegador.

## Recuperación del canal de actualizaciones de AyusOS

AiO y AyusOS Control Centre **1.6.13** instalan la clave pública renovada de AyusOS desde el repositorio APT firmado de AiO. Al configurar el paquete, la integración añade esa clave al llavero existente y migra los canales oficiales `apt-stable` y `apt-stable-v2` a **apt-stable-v3**. No se desactiva la validación de firmas. Se mantiene la ruta del llavero que exige el actualizador instalado y se conservan las claves anteriores.

1. Actualiza primero **AiO y AyusOS Control Centre a 1.6.12 o posterior** mediante el canal estable de AiO.
2. Cierra y vuelve a abrir el Centro de Control de AyusOS.
3. Abre **Actualizar AyusOS → Comprobar actualizaciones**. Se pedirá autorización para actualizar los índices APT.
4. Instala **AyusOS 1.5.1** desde el actualizador. Incluye los accesos «Actualización de paquetes» y «Gestor de software», con sus iconos, y conserva la instantánea previa de Timeshift del proceso habitual.

La migración guarda el canal y el llavero anteriores con el sufijo `.pre-v3` y no reescribe automáticamente repositorios personalizados, enlaces simbólicos ni configuraciones que omiten la verificación de firmas. La clave privada no se distribuye en los paquetes ni se instala en los equipos de los usuarios.

La versión 1.6.13 también reconoce los permisos 664 que tenía el archivo oficial de fuentes en el llavero 2.0 y los normaliza a 644 antes de migrar. Se conservan las comprobaciones de propietario, grupo y contenido oficial; los archivos modificables por cualquier usuario y los canales personalizados no se migran.

## Nombres personalizados en el menú de GRUB

En **Inicio**, pulsa **Cargar ajustes de GRUB → Editar nombres de entradas**. Selecciona la entrada y escribe el nombre que quieras ver al arrancar (hasta 120 caracteres). **Guardar nombre** solicita autorización, regenera el menú y valida su sintaxis antes de sustituir la configuración activa. **Nombre original** elimina el nombre personalizado de esa entrada y vuelve a generar el título del sistema.

Los nombres se vinculan al identificador de cada entrada, incluidas las de los submenús, y se guardan separados de los parámetros de arranque. Se conservan al aplicar ajustes o actualizar GRUB desde AiO. La app también los reaplica después de las actualizaciones habituales de paquetes y kernels, y desde el acceso `sudo update-grub` de su consola. Si se ejecuta `update-grub` directamente desde otra terminal, usa después **Inicio → Actualizar GRUB** para recuperarlos.

Antes de sustituir el menú se valida con `grub-script-check` y se conserva la configuración anterior en `grub.cfg.aio-backup`. Si la regeneración falla, el menú activo y los nombres guardados anteriormente se conservan. Se muestran las entradas que tienen un identificador estable; no se cambian sus instrucciones de carga del sistema operativo.
