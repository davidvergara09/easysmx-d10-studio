# EasySMX D10 Studio

<p align="center">
  <strong>Configurador de Escritorio Open-Source No Oficial para el Mando EasySMX D10</strong>
</p>

<p align="center">
  🌐 <strong>Idioma:</strong> <a href="README.md">English</a> &nbsp;|&nbsp; <strong>Español</strong>
</p>

<p align="center">
  <img alt="Plataforma: Windows 10/11" src="https://img.shields.io/badge/Plataforma-Windows%2010%20%2F%2011-0078D4?logo=windows">
  <img alt="Python: 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white">
  <img alt="Seguridad: Anti-Brick Activo" src="https://img.shields.io/badge/Anti--Brick-OTA%200x53%200x11%20Bloqueado-10B981">
  <img alt="Licencia: MIT" src="https://img.shields.io/badge/Licencia-MIT-slate">
</p>

---

**EasySMX D10 Studio** es una aplicación de escritorio de código abierto para Windows desarrollada mediante ingeniería inversa del protocolo USB HID del EasySMX D10 (`VID_11C0 & PID_5505`, interfaz `MI_02`, `UsagePage 0xFFA0`), diseñada para configurar palancas traseras, macros, iluminación RGB, curvas de sticks/gatillos, vibración, turbo e IMU sin depender de combinaciones de botones en el mando.

> [!IMPORTANT]
> **Herramienta Comunitaria y Protección Anti-Brick**
> - Este proyecto **no está afiliado ni respaldado por EasySMX**.
> - Los paquetes de actualización / bootloader OTA (`CMD 0x53`, subcomando `0x11`) están **estrictamente bloqueados** tanto en el codificador de protocolo (`protocol.py`) como en la capa de escritura Win32 HID (`hid_win32.py`). La aplicación únicamente escribe configuración en RAM y guarda perfiles de usuario en Flash (`CMD 0x34`).
> - Los actualizadores `.exe` oficiales de EasySMX **no** se incluyen en este repositorio. Si necesitas actualizar el firmware del mando o del receptor, descárgalos directamente desde la página oficial de soporte de EasySMX.

---

## Características principales

| Sección | Funciones |
| :--- | :--- |
| **Palancas traseras (`M1` / `M2`) y remapeo** | Asignación libre de botones (`A/B/X/Y/LB/RB/LT/RT/L3/R3/Select/Start/Cruceta`), **combos simultáneos** y **macros por pasos** con tiempos configurables (`Hold` / `Wait` en ms) y modo de disparo *Mantener* o *Alternar*. |
| **Estudio RGB calibrado por firmware** | Previsualización en tiempo real sincronizada con el motor SPI de 10 ms del mando (`0x135c8` / `0x13a34`):<br>• **Fijo:** color sólido uniforme en los 14 LEDs.<br>• **Respiración:** pulso lineal uniforme (`6.0s` al `0%` → `2.0s` al `100%`).<br>• **Arcoíris:** color sólido uniforme en todo el mando recorriendo los 6 vértices RGB (`18.0s` al `0%` → `6.0s` al `100%`).<br>• **Cascada:** onda arcoíris de 7 tonos simétrica en ambas empuñaduras (`13.2s` al `0%` → `1.2s` al `100%`). |
| **Sticks TMR y Gatillos** | Zonas muertas interiores, límite exterior, curvas de respuesta de 2 puntos (`P1` / `P2`), inversión independiente de ejes X/Y, anillo de telemetría en vivo y preajustes rápidos **Lineal / FPS**. |
| **Vibración, Turbo e IMU 6-Ejes** | Control independiente de motores izquierdo/derecho con prueba instantánea en RAM, ráfaga Turbo por botón (`1–30 Hz`) y monitor en vivo `AX..GZ` con burbuja de inclinación calibrada. |
| **Perfiles y cambio en caliente** | **Aplicar en RAM** (pruebas rápidas), **Guardar en Flash** (permanente incluso al volver a **X-Input**), Exportar/Importar JSON, Restablecer de fábrica y reconexión automática **X-Input ↔ D-Input** sin perder cambios sin guardar. |

---

## Requisitos

- **Sistema operativo:** Windows 10 u 11 (usa I/O asíncrona Win32 `setupapi` / `hid` / `kernel32` vía `ctypes`).
- **Python:** 3.10 o superior.
- **Entorno gráfico:**
  - **Interfaz principal:** **Microsoft Edge** integrado en Windows (ventana tipo app `--app` con SVG interactivo).
  - **Modo clásico (`--tk`) y pruebas:** **Pillow** (`pillow>=10.0.0`).
- **Conexión:** Mando EasySMX D10 conectado por **cable USB** en modo **D-Input**.

---

## Inicio rápido

### 1. Clonar e instalar dependencias
```powershell
git clone https://github.com/davidvergara09/easysmx-d10-studio.git
cd easysmx-d10-studio
pip install -r requirements.txt
```

### 2. Cambiar el mando a modo D-Input
La interfaz HID de configuración (`MI_02`, `VID_11C0 & PID_5505`) únicamente aparece en modo **D-Input**:
1. Conecta el EasySMX D10 por **USB**.
2. Pásalo a **D-Input** (manteniendo pulsado `Select + Start` durante ~2 segundos o usando el selector trasero).
3. Abre **EasySMX D10 Studio**.
4. Configura tus palancas, macros, curvas o RGB y pulsa **Guardar en Flash (Permanente)**.
5. Al volver a **X-Input** (`VID_045E & PID_028E`) para jugar en PC, **toda tu configuración guardada en Flash permanece activa**.

### 3. Ejecutar la aplicación
- **Forma rápida en Windows:** Doble clic en `EasySMX D10 Configurator.bat`
- **Desde terminal (UI moderna con Edge App):**
  ```powershell
  python -m d10_configurator.main
  ```
- **Interfaz clásica Tkinter (respaldo):**
  ```powershell
  python -m d10_configurator.main --tk
  ```

---

## Ejecutar pruebas unitarias

```powershell
python -m unittest discover -s tests -v
```

---

## Generar un `.exe` portable para Windows (Opcional)

Para publicar un ejecutable en **GitHub Releases** dirigido a usuarios que no quieran instalar Python:

```powershell
pip install pyinstaller pillow
pyinstaller --noconfirm --onefile --windowed ^
  --name "EasySMX D10 Studio" ^
  --paths . ^
  --add-data "d10_configurator/web_ui;d10_configurator/web_ui" ^
  d10_configurator/main.py
```

El ejecutable final se generará en `dist/EasySMX D10 Studio.exe`.

---

## Estructura del proyecto

```text
easysmx-d10-studio/
├── EasySMX D10 Configurator.bat     # Lanzador directo en Windows (pythonw / python)
├── requirements.txt                 # Dependencia Python (Pillow)
├── d10_configurator/
│   ├── main.py                      # Punto de entrada (soporte --tk)
│   ├── desktop.py                   # Lanzador Edge App + respaldo Tkinter
│   ├── server.py                    # Backend local HTTP/1.1 y gestor de estado
│   ├── session.py                   # Sesión MI_02 segura, telemetría 500Hz y hot-plug
│   ├── hid_win32.py                 # Transporte Win32 SetupAPI/HID + bloqueo OTA
│   ├── protocol.py                  # Códecs binarios D10, protocolos y guarda SafetyError
│   ├── artwork.py                   # Motor gráfico Pillow/Tkinter y cálculo LED calibrado
│   ├── widgets.py                   # Controles personalizados Tkinter y visor IMU
│   ├── ui.py                        # Interfaz Tkinter clásica
│   └── web_ui/                      # Interfaz web SVG interactiva (HTML/CSS/JS)
└── tests/
    ├── test_protocol.py             # Pruebas de protocolo, bloqueo OTA y modos RGB
    ├── test_server.py               # Pruebas de API HTTP y guardado en Flash
    └── test_session.py              # Pruebas de hot-plug X-Input <-> D-Input
```

---

## Licencia

Publicado bajo la [Licencia MIT](LICENSE).
