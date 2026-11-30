# Finanzas personales con Trade Republic

Uso Trade Republic como cuenta principal y quería controlar mis gastos, pero
ninguna app de finanzas personales se conecta a Trade Republic de forma
automática. Así que me hice la mía. Esto es solo un proyecto personal que no pretendo deployear,
a no ser que exista interés para ello.

He intentado que tenga la misma UI que la original de Trade Republic. 

![Trade Republic UI](https://github.com/sergicasesalonso/Trade-Republic-Personal-Finances/blob/main/design/screenshot.png)


Es un programa que corre en mi ordenador: descarga los movimientos de mi cuenta
con [pytr](https://github.com/pytr-org/pytr) y me enseña un dashboard con mis
gastos por categoría, objetivos de ahorro mensuales, cuánto puedo gastar cada
día para cumplirlos y cómo va mi cartera.

Mis credenciales y mis datos no salen de mi ordenador: el teléfono y el PIN se
guardan en el almacén seguro del sistema y todo lo demás vive en la carpeta de
datos del usuario (`%LOCALAPPDATA%\Finanzas` en Windows; se puede cambiar con
`FINANZAS_DATA_DIR`).

## Cómo lo uso

```bash
pip install -e .

# Solo la primera vez: pide teléfono (+34...) y PIN; luego confirmas en la app
finanzas login

# Descargar o actualizar mis movimientos y la cartera
finanzas sync            # --full para volver a descargar todo el historial

# Abrir el dashboard en http://localhost:8501
streamlit run app.py
```

Puedo repetir la sincronización cuando quiera: solo descarga lo nuevo, no
duplica movimientos y respeta las categorías que he cambiado a mano.
`finanzas status` dice cuándo fue la última. Si solo quieres probarlo,
`finanzas demo` crea datos de ejemplo (y en Ajustes puedes activarlos).

## Tests

```bash
python -m pytest
```
