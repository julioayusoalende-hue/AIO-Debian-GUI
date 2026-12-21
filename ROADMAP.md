# AiO Debian GUI 1.7.0 — hoja de ruta de consolidación

Fecha de referencia: 21 de diciembre de 2026. Base: estable 1.6.19.
Objetivo: cerrar los riesgos conocidos antes de añadir nuevas funciones. Este documento
es un plan de desarrollo, no una declaración de funcionalidades verificadas.

| Prioridad | Área | Estado |
| --- | --- | --- |
| Alta | Fuentes APT Deb822 y formato clásico | Primera corrección propuesta; pendiente CI y pruebas de integración |
| Alta | Helper y Polkit | Segunda corrección propuesta; pruebas dirigidas satisfactorias; pendiente CI e integración |
| Media | Simulación APT | Correcciones propuestas y pruebas dirigidas satisfactorias; pendiente integración |
| Media | Debian 12 y 13 | Matriz CI existente habilitada para testing; ejecución completa pendiente |
| Baja | Separación Flatpak y regresiones APT | Implementada según auditoría; mantener pruebas |

## Fase 1 — fuentes APT

- [x] Compartir el análisis de fuentes entre diagnóstico y escritura del helper Debian.
- [x] Respetar Enabled: no, continuaciones de campos, comentarios y entradas independientes.
- [x] Limitar cambios automáticos a URI oficiales reconocidas; no modificar repositorios
  de terceros, entradas mixtas o fuentes ambiguas. Los mirrors personalizados quedan
  fuera de la automatización y requieren revisión manual.
- [x] Mantener copia previa, sustitución atómica por archivo y rechazo de enlaces simbólicos.
- [x] Ejecutar pruebas locales dirigidas a la modificación transaccional.
- [x] Revisar diagnóstico Ubuntu y representación Deb822 en el gestor de software.
- [ ] Validar CI completa y casos reales Debian 12 y 13.
- [x] Revertir fuentes Debian ya modificadas si falla una escritura posterior o la renovación de índices, sin sobreescribir cambios externos detectados; pruebas dirigidas satisfactorias.
- [ ] Validar rollback multipaquete en Debian real; la habilitación de repositorios oficiales Ubuntu sigue delegada en add-apt-repository.

## Fase 2 — frontera de privilegios

- [x] Revisar las rutas de mantenimiento, reloj, GRUB, backup APT y gestor de software.
- [x] Retirar la anotación gráfica de la acción de mantenimiento; el reloj conserva su permiso limitado.
- [x] Limitar extensiones privilegiadas a la ruta del sistema y comprobar propietario, permisos y symlinks.
- [x] Validar UID del solicitante y nombre de tarea; reconocer exclusivamente la regla Polkit de AiO.
- [x] Rechazar excepciones globales y locales de autenticación APT en la vía de instalación silenciosa.
- [x] Ejecutar pruebas dirigidas de frontera de privilegios, reglas y fuentes APT.
- [ ] Validar el flujo completo de autenticación en Debian 12/13 y AyusOS.
- [ ] Validar argumentos, rutas, propiedad de archivos, entorno y llamadas privilegiadas;
  evitar ampliar permisos implícitos y preservar las autorizaciones explícitas.
- [ ] Mantener la opción voluntaria de autorización sin contraseña, limitada a su alcance
  legítimo; probar sesión local activa, cancelación, sesión no autorizada y ausencia de agente.
- [ ] Cubrir los casos negativos con pruebas que no cambien el sistema anfitrión.

## Fase 3 — simulación APT

- [x] Comparar instalación, actualización y eliminación del gestor de software con el plan revisado; volver a simular también instalaciones DEB locales.
- [x] Compartir el bloqueo de mantenimiento en las operaciones APT del gestor de software y detener la cola cuando cambia un plan.
- [x] Simular autoremove programado y bloquear instalaciones inesperadas.
- [ ] Confirmar en sistemas reales el comportamiento de APT, cambios de kernel y controladores.
- [x] Bloquear eliminaciones durante instalación/actualización y planes modificados; probar salida incompleta, simulación fallida y cambios en las operaciones.
- [ ] Validar interacciones concurrentes con gestores externos; la simulación previa no es una transacción atómica con APT.
- [x] Mantener el modo desatendido y su recuperación controlada de dpkg; no añadir reinicios automáticos.

## Fase 4 — integración y publicación

- [x] Preparar versión candidata 1.7.0 y changelog sin alterar la estable publicada.
- [x] Habilitar integración y build sobre PRs destinados a testing; no enmascarar errores por las tuberías de shell; preparar prueba de actualización desde la base estable 1.6.19 fijada por SHA.
- [x] Ejecutar pruebas dirigidas locales de APT, Deb822 y frontera de privilegios.
- [ ] Obtener resultados de la matriz CI; la ejecución local no dispone de Docker, GTK/Xvfb ni pytest.

- [ ] Validar DEB y pruebas completas en Debian 12 (bookworm) y Debian 13 (trixie).
- [ ] Probar instalación limpia, actualización desde estable, desinstalación, GTK,
  Polkit, systemd, fuentes .list/.sources y coexistencia con Flatpak.
- [ ] Mantener compatibilidad Ubuntu anunciada y pruebas de no regresión.
- [ ] Revisar resultados antes de incorporar cambios a testing; publicar preversiones
  solo tras CI satisfactoria, con notas y lista de limitaciones.
- [ ] Promover a 1.7.0 estable únicamente tras validación y autorización de publicación.

## Criterio de aceptación

La estable 1.6.19 permanece intacta hasta que se cierren las fases, pasen las pruebas
y se autorice una nueva publicación. No introducir funcionalidades ajenas durante esta serie.
