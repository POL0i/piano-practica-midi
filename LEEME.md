# Practicador de Piano · MIDI y Notas Cayendo

Aplicación visual para Linux diseñada para tu **Yamaha PSR-E413** (y cualquier teclado USB-MIDI).

## 1. Conectar tu Yamaha PSR-E413
1. Conecta el cable **USB-A a USB-B** al puerto **`USB TO HOST`** detrás del teclado y a tu computadora.
2. En el teclado, presiona **Function** y asegúrate de tener:
   * **PC Mode:** `OFF`
   * **Local Control:** `ON` (para escucharlo en los altavoces del teclado)
   * **Keyboard Out:** `ON`
3. Abre el programa y pulsa **🎹 Refrescar MIDI** si lo conectaste después de abrir la ventana.

## 2. Cómo ejecutarlo
```bash
/usr/bin/python3 /home/denis/Documentos/Piano-Practica/piano_app.py
```

## 3. Modos de práctica
* **Práctica (Espera tu nota):** La canción se detiene en cada nota o acorde y **espera a que pulses las teclas correctas** en tu Yamaha antes de avanzar.
* **Normal (Tempo real):** Las notas caen continuamente a la velocidad que elijas (`25%` a `120%`).
* **Mano Izquierda (Azul) / Mano Derecha (Verde):** Puedes aislar una sola mano para automatizar las octavas o tríadas de la izquierda antes de juntar ambas.
* **Bucle de compases:** Marca `Bucle compases` (ej. compás 1 a 4) para repetir solo la sección difícil.
