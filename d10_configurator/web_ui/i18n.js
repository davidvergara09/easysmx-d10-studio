/* EasySMX D10 Studio - lightweight i18n (Spanish source strings are the keys).
 *
 * - tx("Texto en español", { n: 3 }) returns the English text when the UI language is "en",
 *   filling {placeholders}. Unknown keys fall back to the Spanish source.
 * - translateStaticDom() translates the static HTML (text nodes + title/placeholder) once per
 *   language switch, remembering the original Spanish so switching back works.
 * - Language: saved setting ("es"/"en") or, when unset, the Windows/browser language.
 */
(function (global) {
  "use strict";

  const EN = {
    // ---- Shell, navigation, status ----
    "MODO DEMO": "DEMO MODE",
    "Buscando mando...": "Looking for controller...",
    "Detectando puerto D-Input": "Detecting D-Input port",
    "Batería": "Battery",
    "Reconectar / Leer perfil": "Reconnect / Read profile",
    "Vista General": "Overview",
    "Resumen y prueba rápida": "Summary and quick test",
    "Botones y M1/M2": "Buttons & M1/M2",
    "Palancas, combos y macros": "Paddles, combos and macros",
    "Sticks y Gatillos": "Sticks & Triggers",
    "Zonas muertas y curvas": "Deadzones and curves",
    "Iluminación RGB": "RGB Lighting",
    "Rueda cromática y efectos": "Colour wheel and effects",
    "Vibración, Turbo e IMU": "Rumble, Turbo & IMU",
    "Motores, ráfaga, giro y USB": "Motors, turbo, gyro and USB",
    "Anti-Brick Activo": "Anti-Brick Active",
    "OTA 0x53 0x11 bloqueado": "OTA 0x53 0x11 blocked",
    "Mando en modo X-Input": "Controller in X-Input mode",
    "Pásalo a D-Input (Select + Start 2s o interruptor trasero) para aplicar o leer cambios. Tus ediciones en pantalla se conservan automáticamente.":
      "Switch it to D-Input (Select + Start for 2 s or the rear switch) to apply or read settings. Your on-screen edits are kept automatically.",
    "Comprobar ahora": "Check now",
    "D-Input Conectado": "D-Input Connected",
    "Interfaz MI_02 activa": "MI_02 interface active",
    "Modo X-Input": "X-Input Mode",
    "Esperando retorno a D-Input": "Waiting for D-Input",
    "Mando detectado en modo X-Input (Xbox 360)": "Controller detected in X-Input mode (Xbox 360)",
    "En X-Input el firmware oculta el puerto HID. Tus cambios en pantalla se mantienen: cambia a D-Input (Select + Start 2s o switch trasero) y Studio reconectará automáticamente.":
      "In X-Input the firmware hides the HID port. Your on-screen changes are kept: switch to D-Input (Select + Start for 2 s or the rear switch) and Studio reconnects automatically.",
    "Desconectado": "Disconnected",
    "Conecta tu EasySMX D10 por USB": "Connect your EasySMX D10 over USB",
    "Mando no detectado en D-Input": "Controller not detected in D-Input",
    "Conecta el EasySMX D10 por USB y cambia a D-Input para leer o guardar cambios (reconexión automática activa).":
      "Connect the EasySMX D10 over USB and switch to D-Input to read or save settings (auto-reconnect is on).",
    "Modo detectado: {mode}": "Detected mode: {mode}",
    "Ningún VID EasySMX D10 detectado.": "No EasySMX D10 VID detected.",
    "USB: escaneando...": "USB: scanning...",
    "Cambios pendientes de aplicar al mando": "Changes not yet applied to the controller",
    "Activo en RAM (pulsa Guardar en Flash para conservarlo al apagar)": "Active in RAM (press Save to Flash to keep it after power-off)",
    "Sincronizado con el mando": "In sync with the controller",

    // ---- Overview ----
    "Vista Frontal": "Front view",
    "Vista Trasera (M2 / M1)": "Rear view (M2 / M1)",
    "Base de carga Dock RGB": "RGB charging dock",
    "En reposo": "Idle",
    "Palancas Traseras M1 / M2": "Back paddles M1 / M2",
    "Configurar →": "Configure →",
    "Mapeo estándar activo": "Standard mapping",
    "{n} botones reasignados": "{n} buttons remapped",
    "Personalizar →": "Customize →",
    "Velocidad: {n}%": "Speed: {n}%",
    "Sticks TMR y Gatillos": "TMR sticks & triggers",
    "Ajustar curvas →": "Tune curves →",
    "Motores y Turbo": "Motors & turbo",
    "Abrir todo →": "Open all →",
    "Izq. {l}% · Der. {r}%": "Left {l}% · Right {r}%",
    "Probar vibración ⚡": "Test rumble ⚡",
    "Apagado": "Off",
    "Libre": "Free",
    "Macro ({n}p)": "Macro ({n} steps)",

    // ---- Buttons tab ----
    "Diagrama Interactivo de Controles": "Interactive controller diagram",
    "Haz clic directamente en cualquier botón o palanca del mando para configurarlo": "Click any button or paddle on the controller to configure it",
    "Frontal": "Front",
    "Trasera (M2 / M1)": "Rear (M2 / M1)",
    "M2 (Tras. Izq)": "M2 (Rear L)",
    "M1 (Tras. Der)": "M1 (Rear R)",
    "Palanca Trasera M1 (Derecha al voltear)": "Back paddle M1 (right when flipped)",
    "Palanca Trasera M2 (Izquierda al voltear)": "Back paddle M2 (left when flipped)",
    "Restaurar todo 1:1": "Reset all 1:1",
    "Desactivado": "Off",
    "1 Botón": "1 Button",
    "Combo": "Combo",
    "Macro (16 pasos)": "Macro (16 steps)",
    "Esta palanca trasera quedará libre y no ejecutará ninguna acción.": "This back paddle stays free and does nothing.",
    "Elige el botón que activará esta palanca:": "Choose the button this paddle triggers:",
    "Activa varios botones simultáneos al pulsar:": "Press several buttons at once:",
    "Ningún botón seleccionado": "No button selected",
    "Combo: ": "Combo: ",
    "Selecciona 2 o más botones simultáneos": "Select 2 or more simultaneous buttons",
    "Disparo de macro:": "Macro trigger:",
    "+ Añadir paso": "+ Add step",
    "Calibrar botones": "Calibrate buttons",
    "Grabar macro": "Record macro",
    "Vaciar macro": "Clear macro",
    "Calibración requerida para grabar macros desde el mando.": "Calibration is required to record macros from the controller.",
    "La grabación depende de la tasa de muestreo de telemetría; revisa los tiempos antes de aplicar.":
      "Recording depends on the telemetry sample rate; review the timings before applying.",
    "Al pulsar este botón físico, el mando enviará:": "When this physical button is pressed, the controller sends:",
    'Cuando pulses físicamente "{btn}", el mando emitirá:': 'When you physically press "{btn}", the controller sends:',
    "Volver a función original": "Restore original function",
    "Reasignaciones activas": "Active remaps",
    "Todos los botones frontales están en 1:1 original": "All front buttons use their original 1:1 mapping",
    'Sin pasos aún. Pulsa "+ Añadir paso" para grabar la secuencia.': 'No steps yet. Press "+ Add step" to build the sequence.',
    "Puls": "Hold",
    "Esp": "Wait",
    "Editar": "Edit",
    "Editar paso {n}": "Edit step {n}",
    "Nuevo paso de macro": "New macro step",
    "Máximo 16 pasos por macro": "Maximum 16 steps per macro",
    "Selecciona al menos un botón": "Select at least one button",
    "El botón Home no se puede reasignar en el firmware del D10": "The Home button cannot be remapped on the D10 firmware",

    // ---- Sticks & triggers ----
    "Stick Izquierdo (LS)": "Left stick (LS)",
    "Stick Derecho (RS)": "Right stick (RS)",
    "Lineal": "Linear",
    "FPS Precisión": "FPS precision",
    "Ágil": "Agile",
    "El mando envía la salida final ya procesada por dead zone y curva": "The controller reports the final output already processed by deadzone and curve",
    "Posición en vivo": "Live position",
    "Arrastra P1 / P2 en la curva": "Drag P1 / P2 on the curve",
    "Invertir Eje X": "Invert X axis",
    "Invertir Eje Y": "Invert Y axis",
    "Zona muerta int.": "Inner deadzone",
    "Límite exterior": "Outer limit",
    "P1 Entrada": "P1 input",
    "P1 Salida": "P1 output",
    "P2 Entrada": "P2 input",
    "P2 Salida": "P2 output",
    "Gatillo Izquierdo (LT)": "Left trigger (LT)",
    "Gatillo Derecho (RT)": "Right trigger (RT)",
    "Estándar": "Standard",
    "Hair Trigger FPS": "FPS hair trigger",
    "Intercambio de sticks en firmware (": "Firmware stick swap (",
    ", sin comando de escritura verificado):": ", no verified write command):",
    "Estándar (0)": "Standard (0)",
    "Estándar (0) · Solo lectura": "Standard (0) · Read-only",
    "Intercambiado ({n}) · Solo lectura": "Swapped ({n}) · Read-only",
    "Solo lectura": "Read-only",

    // ---- RGB ----
    "Iluminación en el EasySMX D10": "Lighting on the EasySMX D10",
    "Calibrado por firmware: en Arcoíris todo el mando cambia gradualmente (6s–18s); en Cascada fluye una onda multicolor":
      "Firmware-calibrated: in Rainbow the whole controller fades gradually (6s–18s); in Waterfall a multicolour wave flows",
    "Base Dock": "Dock",
    "Estudio RGB": "RGB studio",
    "Encender LEDs": "LEDs on",
    "Fijo": "Solid",
    "Color sólido": "Static colour",
    "Respiración": "Breathing",
    "Pulso lineal (2s–6s)": "Linear pulse (2s–6s)",
    "Arcoíris": "Rainbow",
    "Sólido gradual (6s–18s)": "Gradual solid (6s–18s)",
    "Cascada": "Waterfall",
    "Onda 14 LEDs (1.2s–13.2s)": "14-LED wave (1.2s–13.2s)",
    "Brillo": "Brightness",
    "Velocidad del efecto": "Effect speed",
    "Aplicar al mando en vivo (RAM) mientras ajustas": "Apply to the controller live (RAM) while adjusting",

    // ---- Extras ----
    "Motores de Vibración": "Rumble motors",
    "Probar ahora ⚡": "Test now ⚡",
    "Control independiente de los motores asimétricos alojados en los agarres.": "Independent control of the asymmetric motors in the grips.",
    "Motor Izquierdo (Grave)": "Left motor (low)",
    "Motor Derecho (Agudo)": "Right motor (high)",
    "Sensor IMU 6-Ejes en Vivo": "Live 6-axis IMU",
    "Telemetría MI_02": "MI_02 telemetry",
    "gyro_raw (Solo lectura): --": "gyro_raw (read-only): --",
    "gyro_raw (Solo lectura): ": "gyro_raw (read-only): ",
    "gyro_raw (Solo lectura): sin datos": "gyro_raw (read-only): no data",
    "Turbo / Disparo Rápido": "Turbo / rapid fire",
    "Apagar todo": "Turn all off",
    "Modos X-Input / D-Input y Diagnóstico": "X-Input / D-Input modes & diagnostics",
    "Escanear interfaces HID": "Scan HID interfaces",
    "Copiar diagnóstico": "Copy diagnostics",
    "OTA Bloqueado": "OTA blocked",
    "Hot-Plug automático:": "Automatic hot-plug:",
    "Al pasar el mando a X-Input y volver a D-Input (": "When you switch the controller to X-Input and back to D-Input (",
    "o interruptor trasero), Studio reconecta sin perder tus cambios.": "or the rear switch), Studio reconnects without losing your changes.",
    "Uso en juegos (X-Input):": "Gaming (X-Input):",
    "Configura aquí en D-Input y pulsa": "Configure here in D-Input and press",
    "Guardar en Flash": "Save to Flash",
    "; al cambiar a X-Input el mando mantiene macros, curvas y RGB.": "; after switching to X-Input the controller keeps macros, curves and RGB.",
    "Seguridad:": "Safety:",
    "El paquete OTA (": "The OTA packet (",
    ") está estrictamente bloqueado en protocolo e I/O HID.": ") is strictly blocked in the protocol and HID I/O layers.",

    // ---- Verification & action bar ----
    "Diferencias detectadas tras verificar en RAM": "Differences found after RAM verification",
    "Guardar de todos modos": "Save anyway",
    "Cerrar": "Close",
    "Ver detalles de verificación": "Show verification details",
    "Verificado ✔": "Verified ✔",
    "Diferencias detectadas ({n})": "Differences found ({n})",
    "Sin relectura RAM": "No RAM readback",
    "Diferencias detectadas tras verificar ({n})": "Differences found after verifying ({n})",
    "Advertencia de verificación: {e}": "Verification warning: {e}",
    "No se pudo releer": "Could not read back",
    "Verificación completada sin diferencias": "Verification passed with no differences",
    "Todos los parámetros comparables coinciden con el mando.": "All comparable settings match the controller.",
    "Esperado: {v}": "Expected: {v}",
    "Leído: {v}": "Read: {v}",
    "Campos omitidos en comparación: {v}": "Fields skipped in comparison: {v}",
    "Perfiles": "Profiles",
    "Respaldos": "Backups",
    "Exportar JSON": "Export JSON",
    "Importar JSON": "Import JSON",
    "Fábrica...": "Factory...",
    "Aplicar en RAM": "Apply to RAM",
    "Guardar en Flash (Permanente)": "Save to Flash (permanent)",
    "Aplicando cambios en RAM...": "Applying changes to RAM...",
    "Aplicando y guardando en Flash del mando...": "Applying and saving to the controller's Flash...",
    "Forzando guardado en Flash...": "Forcing Flash save...",
    "Aplicado en RAM, pero se detectaron diferencias en la verificación": "Applied to RAM, but verification found differences",
    "Ajustes aplicados en RAM (activos mientras siga encendido)": "Settings applied to RAM (active until power-off)",
    "Ajustes aplicados en RAM: {n} cambio(s) enviados (activos mientras siga encendido)":
      "Settings applied to RAM: {n} change(s) sent (active until power-off)",
    "Sin cambios que enviar: el mando ya tenía estos ajustes": "Nothing to send: the controller already has these settings",
    "Guardado permanentemente en Flash (conservado incluso en X-Input)": "Saved permanently to Flash (kept in X-Input too)",
    "Mando leído correctamente": "Controller read successfully",
    "Modo actual: ": "Current mode: ",
    "D-Input reconectado automáticamente (tus cambios se conservaron)": "D-Input reconnected automatically (your changes were kept)",
    "Mando conectado y perfil cargado": "Controller connected and profile loaded",
    "Aviso: no se pudo guardar el borrador local": "Warning: the local draft could not be saved",
    "Error de comunicación": "Communication error",

    // ---- Macro modal / recorder / calibration ----
    "Botones pulsados simultáneamente en este paso:": "Buttons pressed together in this step:",
    "Duración pulsación (ms, mín. 10)": "Hold time (ms, min. 10)",
    "Espera tras soltar (ms, mín. 10)": "Wait after release (ms, min. 10)",
    "Cancelar": "Cancel",
    "Guardar paso": "Save step",
    "Detener grabación ({e}s / {m}s)": "Stop recording ({e}s / {m}s)",
    "Aviso:": "Warning:",
    "Calibración lista ({a}/{b} botones)": "Calibration ready ({a}/{b} buttons)",
    "Sin calibrar: pulsa «Calibrar botones» antes de grabar.": "Not calibrated: press “Calibrate buttons” before recording.",
    "Sin calibración guardada todavía.": "No saved calibration yet.",
    "Muestreo: {a} muestras/s · Máx. intervalo: {b} ms · Huecos (>20 ms): {c}": "Sampling: {a} samples/s · Max gap: {b} ms · Gaps (>20 ms): {c}",
    "Macro grabado en borrador ({n} pasos). Revisa tiempos antes de aplicar.": "Macro recorded as a draft ({n} steps). Review the timings before applying.",
    "No se detectaron pulsaciones calibradas durante la grabación.": "No calibrated presses were detected while recording.",
    "Grabando macro para M{n} (máx. 30s)... Pulsa tus botones y luego «Detener grabación».":
      "Recording macro for M{n} (max 30 s)... Press your buttons, then “Stop recording”.",
    "Calibrar botones (Solo lectura)": "Calibrate buttons (read-only)",
    "Aprende de tu mando los bits reales de cada botón antes de grabar macros (LT/RT usan umbral analógico > 128).":
      "Learns each button's real bits from your controller before recording macros (LT/RT use an analog threshold > 128).",
    "Paso 0 / 0": "Step 0 / 0",
    "Paso {a} / {b} · Calibrados: {c}": "Step {a} / {b} · Calibrated: {c}",
    "Pulsa «Capturar reposo» sin tocar ningún botón.": "Press “Capture idle” without touching any button.",
    "1. Suelta todos los botones y pulsa «1. Capturar reposo».": "1. Release all buttons and press “1. Capture idle”.",
    "2. Mantén pulsado «{btn}» y pulsa «2. Capturar botón» (o «Omitir»).": "2. Hold “{btn}” and press “2. Capture button” (or “Skip”).",
    "Reiniciar / Borrar": "Reset / Clear",
    "1. Capturar reposo": "1. Capture idle",
    "Omitir": "Skip",
    "2. Capturar botón": "2. Capture button",
    "Guardar calibración": "Save calibration",
    "Estado en reposo capturado. Ahora calibra cada botón.": "Idle state captured. Now calibrate each button.",
    "Calibración guardada para grabar macros": "Calibration saved for macro recording",
    "Calibración reiniciada": "Calibration reset",

    // ---- Factory / backups / import-export / HID ----
    "Restablecer valores de fábrica": "Restore factory settings",
    "¿Seguro que quieres restaurar los mapeos, macros M1/M2, zonas muertas, curvas y RGB del mando a sus valores originales de fábrica?":
      "Restore the controller's mappings, M1/M2 macros, deadzones, curves and RGB to their factory defaults?",
    "Sí, restablecer": "Yes, restore",
    "Restableciendo valores de fábrica...": "Restoring factory settings...",
    "Valores de fábrica restaurados en Flash": "Factory settings restored in Flash",
    "Respaldos automáticos": "Automatic backups",
    "Aviso: restaurar un respaldo lo carga solo como borrador en la app. Aún debes pulsar":
      "Note: restoring a backup only loads it as a draft in the app. You still need to press",
    "o": "or",
    "para enviarlo al mando.": "to send it to the controller.",
    "Cargando respaldos...": "Loading backups...",
    "Aún no hay respaldos guardados. Se crean automáticamente al leer el mando o antes de guardar en Flash.":
      "No backups yet. They are created automatically when the controller is read or before saving to Flash.",
    "Restaurar borrador": "Restore as draft",
    "Respaldo cargado como borrador. Pulsa Aplicar en RAM o Guardar en Flash.": "Backup loaded as a draft. Press Apply to RAM or Save to Flash.",
    "Error al listar respaldos": "Could not list backups",
    "Actualizar": "Refresh",
    "Perfil exportado a {f}": "Profile exported to {f}",
    "Perfil importado. Pulsa Aplicar o Guardar en Flash.": "Profile imported. Press Apply or Save to Flash.",
    "JSON inválido: ": "Invalid JSON: ",
    "Diagnóstico copiado al portapapeles": "Diagnostics copied to the clipboard",
    "No se pudo copiar el diagnóstico: ": "Could not copy diagnostics: ",
    "Escáner de interfaces HID (Solo lectura)": "HID interface scanner (read-only)",
    "Solo lectura: consulta SetupAPI y capacidades con acceso 0 (sin enviar comandos ni abrir escritura).":
      "Read-only: queries SetupAPI and capabilities with access 0 (no commands sent, no write handle).",
    "Mostrar todos los dispositivos HID": "Show all HID devices",
    "VID extra (ej. 0x2DC8)": "Extra VID (e.g. 0x2DC8)",
    "Volver a escanear": "Scan again",
    "Copiar JSON": "Copy JSON",
    "Sospechoso": "Suspect",
    "Producto": "Product",
    "Escaneando...": "Scanning...",
    "Escaneando interfaces HID...": "Scanning HID interfaces...",
    "No se encontraron interfaces HID con el filtro actual.": "No HID interfaces match the current filter.",
    "Sí": "Yes",
    "Error escaneando HID": "HID scan failed",
    "Ejecuta un escaneo primero": "Run a scan first",
    "Tabla HID copiada en JSON": "HID table copied as JSON",
    "No se pudo copiar JSON: ": "Could not copy JSON: ",

    // ---- Profile library ----
    "Biblioteca de perfiles": "Profile library",
    "Guarda el borrador actual con un nombre para volver a cargarlo cuando quieras. Cargar un perfil lo deja como borrador: pulsa Aplicar en RAM o Guardar en Flash para enviarlo al mando.":
      "Save the current draft under a name and load it again any time. Loading a profile makes it the draft: press Apply to RAM or Save to Flash to send it to the controller.",
    "Nombre del perfil (ej. FPS competitivo)": "Profile name (e.g. Competitive FPS)",
    "Guardar perfil actual": "Save current profile",
    "Aún no hay perfiles guardados.": "No saved profiles yet.",
    "Cargando perfiles...": "Loading profiles...",
    "Cargar": "Load",
    "Borrar": "Delete",
    "Guardado: {d}": "Saved: {d}",
    "Perfil «{name}» guardado": "Profile “{name}” saved",
    "Perfil «{name}» cargado como borrador. Pulsa Aplicar en RAM o Guardar en Flash.":
      "Profile “{name}” loaded as a draft. Press Apply to RAM or Save to Flash.",
    "¿Borrar el perfil «{name}»?": "Delete profile “{name}”?",
    "Perfil borrado": "Profile deleted",
    "Escribe un nombre para el perfil.": "Enter a name for the profile.",
    "Perfil no encontrado.": "Profile not found.",

    // ---- App settings & updates ----
    "Ajustes de la aplicación": "App settings",
    "Idioma": "Language",
    "Automático (según Windows)": "Automatic (Windows language)",
    "Buscar actualizaciones al abrir (una vez al día)": "Check for updates on start (once a day)",
    "Buscar ahora": "Check now",
    "Versión {v}": "Version {v}",
    "Estás usando la última versión ({v}).": "You are on the latest version ({v}).",
    "Hay una versión nueva: {v}": "A new version is available: {v}",
    "No se pudo comprobar: {e}": "Could not check: {e}",
    "Nueva versión disponible": "New version available",
    "Nueva versión disponible: {v}": "New version available: {v}",
    "Descarga la última versión desde GitHub para tener las mejoras y correcciones más recientes.":
      "Download the latest version from GitHub to get the newest improvements and fixes.",
    "Ver novedades": "What's new",
    "Ahora no": "Not now",
    "Comprobando...": "Checking...",
    "La comprobación de actualizaciones solo consulta la página pública de releases de GitHub; no se envía ningún dato tuyo.":
      "The update check only queries GitHub's public releases page; none of your data is sent.",

    // ---- Simple / advanced interface ----
    "Modo simple": "Simple mode",
    "Cambiar entre modo simple y avanzado": "Switch between simple and advanced mode",
    "Modo simple · cambiar": "Simple mode · switch",
    "Modo avanzado · cambiar": "Advanced mode · switch",
    "Interfaz": "Interface",
    "Simple (recomendado)": "Simple (recommended)",
    "Avanzada (todas las opciones técnicas)": "Advanced (all technical options)",
    "Listo para configurar": "Ready to configure",
    "Tienes cambios sin guardar": "You have unsaved changes",
    "Probando: pulsa «Guardar en el mando» para conservarlo": "Testing: press “Save to controller” to keep it",
    "Guardado en el mando": "Saved on the controller",
    "Guardar en el mando": "Save to controller",
    "Probar sin guardar": "Try without saving",
    "Guardado en el mando. Se mantiene al apagarlo y en todos los modos.": "Saved on the controller. It stays after power-off and in every mode.",
    "No se pudieron guardar los cambios en el mando. Revisa el cable y vuelve a intentarlo.":
      "Couldn't save the changes to the controller. Check the cable and try again.",
    "Lento (6 Hz)": "Slow (6 Hz)",
    "Normal (12 Hz)": "Normal (12 Hz)",
    "Rápido (20 Hz)": "Fast (20 Hz)",
    "Muy rápido (30 Hz)": "Very fast (30 Hz)",
    "Zona muerta {l}% / {r}%": "Deadzone {l}% / {r}%",
    "Sin comprobar": "Not verified",
    "Restaurar un respaldo": "Restore a backup",
    "Restablecer de fábrica...": "Factory reset...",
    "Importar archivo": "Import file",
    "Exportar borrador actual": "Export current draft",

    // ---- Profiles 2.0 ----
    "Mis perfiles": "My profiles",
    "Activa un perfil con un clic": "Switch profiles in one click",
    "+ Nuevo perfil": "+ New profile",
    "Nuevo perfil": "New profile",
    "Deshacer último cambio": "Undo last change",
    "Al activar un perfil se guarda en el mando y se mantiene al apagarlo, con el receptor, por Bluetooth y en X-Input. Para cambiar sus ajustes, pulsa «Editar».":
      "Activating a profile saves it on the controller; it stays after power-off, over the receiver, Bluetooth and X-Input. To change its settings, press “Edit”.",
    "Nombre": "Name",
    "Partir de": "Start from",
    "Icono": "Icon",
    "Crear perfil": "Create profile",
    "Editando:": "Editing:",
    "Dejar de editar este perfil": "Stop editing this profile",
    "Conecta el mando con el cable para activar perfiles.": "Connect the controller with the cable to activate profiles.",
    "Tu mando tiene activo: {name}": "Active on your controller: {name}",
    "Tu mando tiene ajustes personalizados (no coinciden con ningún perfil).": "Your controller has custom settings (they don't match any profile).",
    "Aún no tienes perfiles. Crea uno con «+ Nuevo perfil».": "No profiles yet. Create one with “+ New profile”.",
    "Activo": "Active",
    "Activo en el mando ✓": "Active on controller ✓",
    "Activar": "Activate",
    "Renombrar": "Rename",
    "Duplicar": "Duplicate",
    "copia": "copy",
    "Exportar": "Export",
    "Tienes cambios sin guardar en el editor. ¿Activar «{name}» y descartarlos?": "You have unsaved changes in the editor. Activate “{name}” and discard them?",
    "Activando «{name}»...": "Activating “{name}”...",
    "«{name}» activado y guardado en el mando": "“{name}” activated and saved on the controller",
    "Deshacer": "Undo",
    "Restaurando los ajustes anteriores...": "Restoring the previous settings...",
    "Se restauraron los ajustes anteriores": "Previous settings restored",
    "Tienes cambios sin guardar en el editor. ¿Abrir «{name}» y descartarlos?": "You have unsaved changes in the editor. Open “{name}” and discard them?",
    "Editando «{name}». Cuando termines, pulsa «Guardar en el mando».": "Editing “{name}”. When you're done, press “Save to controller”.",
    "Nuevo nombre para «{name}»:": "New name for “{name}”:",
    "Los ajustes que tienes ahora en el editor": "The settings currently in the editor",
    "Plantilla": "Template",
    "Ya existe un perfil llamado «{name}». ¿Reemplazarlo?": "A profile named “{name}” already exists. Replace it?",
    "Perfil «{name}» importado": "Profile “{name}” imported",
    "Guardado en el mando y en el perfil «{name}»": "Saved on the controller and in the “{name}” profile",
    "Normal": "Normal",
    "FPS competitivo": "Competitive FPS",
    "Carreras": "Racing",
    "Plataformas": "Platformer",
    "El mando no confirmó todos los ajustes; no se guardó. Inténtalo de nuevo.": "The controller didn't confirm every setting, so nothing was saved. Try again.",
    "No hay ningún cambio que deshacer.": "There's nothing to undo.",
    "Ya existe un perfil con ese nombre.": "A profile with that name already exists.",
    "Perfil dañado.": "Damaged profile file.",

    // ---- v1.5: shortcuts and first-run guide ----
    "Acceso directo": "Desktop shortcut",
    "Acceso directo «{file}» creado en el escritorio. Úsalo con el mando conectado por cable.":
      "Shortcut “{file}” created on the desktop. Use it with the controller connected by cable.",
    "Los accesos directos no están disponibles en modo demo.": "Shortcuts aren't available in demo mode.",
    "Los accesos directos solo están disponibles en Windows.": "Shortcuts are only available on Windows.",
    "No se pudo crear el acceso directo.": "Couldn't create the shortcut.",
    "Ver guía de inicio": "Show the getting-started guide",
    "Bienvenido a EasySMX D10 Studio": "Welcome to EasySMX D10 Studio",
    "Conecta el mando con el cable USB": "Connect the controller with the USB cable",
    "El receptor y el Bluetooth no sirven para configurar, pero lo que guardes funciona en todos los modos.":
      "The receiver and Bluetooth can't be used to configure it, but whatever you save works in every mode.",
    "Ponlo en modo D-Input": "Switch it to D-Input",
    "Mantén Select + Start durante 2 segundos, o usa el interruptor trasero.": "Hold Select + Start for 2 seconds, or use the rear switch.",
    "Esperando al mando...": "Waiting for the controller...",
    "✓ Mando conectado y listo": "✓ Controller connected and ready",
    "El mando está en X-Input: mantén Select + Start 2 segundos": "The controller is in X-Input: hold Select + Start for 2 seconds",
    "Elige un perfil y pulsa «Activar»": "Pick a profile and press “Activate”",
    "Se guarda en el mando al instante. Para cambiar botones, sticks o luces, pulsa «Editar» en el perfil.":
      "It's saved on the controller right away. To change buttons, sticks or lights, press “Edit” on the profile.",
    "Consejo: con «Acceso directo» puedes cambiar de perfil desde el escritorio sin abrir la app.":
      "Tip: with “Desktop shortcut” you can switch profiles from the desktop without opening the app.",
    "Empezar": "Get started",

    // ---- Protocol catalog labels (from the Python backend) ----
    "A (Cruz / B en Switch)": "A (Cross / B on Switch)",
    "B (Círculo / A en Switch)": "B (Circle / A on Switch)",
    "X (Cuadrado / Y en Switch)": "X (Square / Y on Switch)",
    "Y (Triángulo / X en Switch)": "Y (Triangle / X on Switch)",
    "LB (Superior Izq.)": "LB (Left bumper)",
    "RB (Superior Der.)": "RB (Right bumper)",
    "LT (Gatillo Izq.)": "LT (Left trigger)",
    "RT (Gatillo Der.)": "RT (Right trigger)",
    "L3 (Clic Stick Izq.)": "L3 (Left stick click)",
    "R3 (Clic Stick Der.)": "R3 (Right stick click)",
    "Cruceta Arriba": "D-pad Up",
    "Cruceta Abajo": "D-pad Down",
    "Cruceta Izquierda": "D-pad Left",
    "Cruceta Derecha": "D-pad Right",
    "M1 (Trasero Der. al voltear)": "M1 (Rear right when flipped)",
    "M2 (Trasero Izq. al voltear)": "M2 (Rear left when flipped)",
    "Fijo (Color sólido)": "Solid (Static colour)",
    "Al pulsar (una vez)": "On press (once)",
    "Al mantener": "While held",
    "Bucle continuo (Toggle)": "Continuous loop (toggle)",
    "Turbo al mantener": "Turbo while held",
    "Auto-Turbo": "Auto turbo",
    "Azul EasySMX": "EasySMX blue",
    "Azul Puro": "Pure blue",
    "Cian Neón": "Neon cyan",
    "Rojo Racing": "Racing red",
    "Verde Esmeralda": "Emerald green",
    "Violeta": "Violet",
    "Naranja": "Orange",
    "Blanco Frío": "Cool white",

    // ---- Frequent backend messages ----
    "El mando está actualmente en modo X-Input. Pásalo a D-Input y vuelve a intentarlo.":
      "The controller is currently in X-Input mode. Switch it to D-Input and try again.",
    "No se encuentra el mando. Conéctalo con el cable y ponlo en modo D-Input (Select + Start 2 s).":
      "The controller can't be found. Connect it with the cable and switch it to D-Input (Select + Start for 2 s).",
    "Se perdió la conexión con el mando durante el envío. Verifica que siga en modo D-Input.":
      "The connection to the controller was lost while sending. Check that it is still in D-Input mode.",
    "Mando no disponible en modo D-Input": "Controller not available in D-Input mode",
    "La verificación en RAM detectó diferencias; no se guardó en Flash": "RAM verification found differences; nothing was saved to Flash",
    "Calibra los botones antes de grabar un macro.": "Calibrate the buttons before recording a macro.",
    "No hay ninguna grabación de macro activa.": "There is no active macro recording.",
    "Inicia primero la captura de estado en reposo.": "Capture the idle state first.",
    "Calibra al menos un botón antes de guardar.": "Calibrate at least one button before saving.",
    "No se recibió telemetría en reposo del mando; comprueba que esté conectado en D-Input.":
      "No idle telemetry received from the controller; check that it is connected in D-Input.",
    "Token de sesión inválido o ausente": "Missing or invalid session token",
  };

  const DICTS = { en: EN };
  const SUPPORTED = ["es", "en"];
  let lang = "es";

  function detectLanguage(saved) {
    if (SUPPORTED.includes(saved)) return saved;
    const nav = (navigator.languages && navigator.languages[0]) || navigator.language || "es";
    return String(nav).toLowerCase().startsWith("es") ? "es" : "en";
  }

  function tx(key, vars) {
    const k = key == null ? "" : String(key);
    const dict = DICTS[lang];
    let out = dict && Object.prototype.hasOwnProperty.call(dict, k) ? dict[k] : k;
    if (vars) {
      out = out.replace(/\{(\w+)\}/g, (m, name) =>
        Object.prototype.hasOwnProperty.call(vars, name) ? String(vars[name]) : m
      );
    }
    return out;
  }

  // Static DOM translation: originals are captured from the initial (Spanish) HTML.
  const textOriginals = new Map(); // Text node -> original Spanish string
  const ATTRS = ["title", "placeholder", "aria-label"];
  let captured = false;

  function captureStaticDom(root) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        const p = node.parentElement;
        if (!p || ["SCRIPT", "STYLE"].includes(p.tagName) || p.closest("svg")) return NodeFilter.FILTER_REJECT;
        return node.nodeValue.trim() ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT;
      },
    });
    let n;
    while ((n = walker.nextNode())) textOriginals.set(n, n.nodeValue);
    root.querySelectorAll("*").forEach((el) => {
      ATTRS.forEach((a) => {
        if (el.hasAttribute(a) && !el.dataset["i18nOrig" + a.replace("-", "")]) {
          el.dataset["i18nOrig" + a.replace("-", "")] = el.getAttribute(a);
        }
      });
    });
    captured = true;
  }

  function translateValue(original) {
    const trimmed = original.trim();
    const collapsed = trimmed.replace(/\s+/g, " ");
    const translated = tx(collapsed);
    if (translated === collapsed) return original;
    const lead = original.match(/^\s*/)[0];
    const trail = original.match(/\s*$/)[0];
    return lead + translated + trail;
  }

  function translateStaticDom(root) {
    const base = root || document.body;
    if (!captured) captureStaticDom(base);
    textOriginals.forEach((orig, node) => {
      if (node.isConnected) node.nodeValue = translateValue(orig);
    });
    base.querySelectorAll("*").forEach((el) => {
      ATTRS.forEach((a) => {
        const orig = el.dataset["i18nOrig" + a.replace("-", "")];
        if (orig !== undefined) el.setAttribute(a, translateValue(orig));
      });
    });
    document.documentElement.lang = lang;
  }

  function setLanguage(next) {
    lang = SUPPORTED.includes(next) ? next : "es";
    return lang;
  }

  global.D10I18n = {
    tx,
    detectLanguage,
    setLanguage,
    getLanguage: () => lang,
    translateStaticDom,
    hasKey: (k) => Object.prototype.hasOwnProperty.call(EN, k),
  };
})(window);
