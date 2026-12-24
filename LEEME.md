# Piano Neón · Practicador Visual MIDI

Aplicación de escritorio para Linux (**Python 3 + GTK 3 + Cairo + `mido` + `numpy`**) diseñada para practicar con un teclado USB-MIDI de 61 teclas (**Yamaha PSR-E413**, `C2`–`C7`) o directamente con el sintetizador integrado de PC.

## 1. Conectar tu Yamaha PSR-E413
1. Conecta el cable **USB-A a USB-B** al puerto **`USB TO HOST`** detrás del teclado y a tu PC.
2. En el teclado, presiona **Function** y verifica:
   * **PC Mode:** `OFF`
   * **Local Control:** `ON` (para escucharlo en los altavoces del teclado)
   * **Keyboard Out:** `ON`
3. Abre la app y pulsa **🎹 Refrescar MIDI** (en `⚙ Ajustes`) si conectaste el teclado después de iniciar.
4. Soporta **pedal de sustain MIDI (CC 64)** con indicador visual en pantalla.

## 2. Ejecución
```bash
python3 piano_app.py
```

## 3. Funcionalidades principales
- **3 Modos de práctica:**
  - **Práctica:** espera a que pulses todas las notas del acorde/paso antes de avanzar.
  - **Normal:** avanza a tempo real, muestra feedback rítmico (`PERFECTO` / `TEMPRANO` / `TARDE`), guarda récords personales y racha máxima.
  - **Demo:** reproduce la canción en el Yamaha (forzando Voz `001 Grand Piano`) o por Audio PC.
- **Partitura sincronizada (Grand Staff):** doble pentagrama (Clave de Sol y Fa) de 4 compases con cursor luminoso, armadura y estilos **Pergamino / Oscura**, más control de opacidad de notas cayendo (`100%` / `40%` / `0%`).
- **Temas visuales:** **Eclipse** (fondo panorámico de concierto con HUD flotante y teclado 3D), **Neón** y **Estudio**.
- **Barra de tiempo interactiva:** clic/arrastre para saltar, `Shift+arrastrar` o clic derecho para crear bucle `[A–B]`, y mapa de calor de errores por compás.
- **Tutor Inteligente:**
  - **Metrónomo y cuenta atrás** (`1 · 2 · 3 · 4`) con audio sintetizado.
  - **Mano fantasma:** acompaña automáticamente la otra mano cuando practicas Izq o Der.
  - **Auto-acelerar bucle:** sube `+5%` la velocidad automáticamente si completas el bucle con `≥ 95%`.
  - **Bucle en compases difíciles:** detecta y selecciona automáticamente los 3 compases con más fallos.
- **Biblioteca visual con buscador y filtros:** búsqueda por texto, filtro por nivel (`Fácil` / `Media` / `Difícil`), previsualización completa del Piano Roll y medalla de récord (`🏆`).
- **Persistencia local:** tus récords y ajustes se guardan automáticamente en `~/.local/share/piano-neon/`.

## 4. Atajos de teclado
| Tecla | Acción |
| :--- | :--- |
| `Espacio` | Iniciar / Pausar |
| `R` | Reiniciar canción |
| `1` / `2` / `3` | Cambiar modo (Práctica / Normal / Demo) |
| `L` | Activar / desactivar bucle `[A–B]` |
| `←` / `→` | Retroceder / avanzar 1 compás (`Shift` = 4 compases) |
| `+` / `-` | Subir / bajar velocidad (`±5%`) |
| `B` | Abrir / cerrar Biblioteca (`/` busca, `Esc` limpia o cierra) |
| `T` | Cambiar tema visual (Eclipse / Neón / Estudio) |
| `H` | Mostrar / ocultar HUD de concierto |
| `P` | Mostrar / ocultar panel de Partitura |
| `G` | Alternar estilo de Partitura (Pergamino / Oscura) |
| `M` | Activar / desactivar Metrónomo y cuenta atrás |
| `F` | Activar / desactivar Mano fantasma |
| `D` | Crear bucle automático en los 3 compases difíciles |
| `?` / `F1` | Mostrar / ocultar ventana de atajos (`Esc` cierra) |
