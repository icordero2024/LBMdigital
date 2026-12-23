# LBM digital — Manual de uso

> LBM digital es un **control interno** de ventas e inventario. **No es facturación electrónica**: sus informes
> no son comprobantes fiscales y no sustituyen las obligaciones tributarias del negocio.

## Abrir el programa
Haga doble clic en el ícono **LBM digital** del escritorio. Se abre el navegador solo. No necesita internet.
Para terminar el día de trabajo puede dejarlo abierto; al apagar la computadora no se pierde nada.
(El botón «Cerrar programa» está al pie de cualquier pantalla.)

## Un día normal, paso a paso
1. **Abrir caja.** Escriba cuánto efectivo hay para empezar (fondo inicial).
2. **Registrar venta.** Escanee el código de barras (o escriba el nombre y toque el artículo). Cambie la cantidad con
   **+** y **−**. Si el artículo no está registrado, toque **Venta rápida** y escriba nombre, cantidad y precio.
3. **Cobrar.** Elija el método:
   - **Efectivo:** escriba cuánto entregó el cliente; el sistema muestra el **vuelto**. Si no alcanza, no deja cobrar.
   - **Tarjeta:** aparece «INGRESAR ₡X EN EL DATÁFONO». Cuando el pago salga bien, toque **Pago realizado**.
   - **SINPE Móvil:** escriba el nombre de quien hizo el SINPE y confirme.
4. **Otro cliente a la vez:** toque «+ Otro cliente (poner en espera)». La venta en curso se guarda y puede volver a ella.
5. **Gastos.** Anote cada pago (luz, agente, bolsas…). Los gastos en **efectivo** se descuentan del efectivo esperado.
6. **Cerrar caja.** Cuente el dinero de la caja y escriba el total. El sistema muestra cuánto **debería** haber, la
   diferencia (faltante o sobrante) y guarda el informe. Puede cerrar aunque haya diferencia.

## Cosas que conviene saber
- **Nunca se bloquea una venta por falta de existencias.** El inventario puede quedar en negativo y se marca como
  «Vendido sin existencias» para que lo revise.
- Si se apaga la computadora a mitad de una venta, **el carrito se conserva**: aparece al volver a entrar.
- Las ventas rápidas **no** cambian el inventario.
- Cada cierre de caja crea automáticamente una copia de seguridad.

## Anular una venta (requiere PIN)
**Historial de ventas → Ver → Anular.** Escriba el motivo y el PIN. El inventario se recupera y queda registrado.
- Si la venta es **de hoy**, deja de contarse en los totales.
- Si es de **una caja ya cerrada**, ese informe no se modifica. La devolución se anota en la caja de hoy:
  si se pagó en **efectivo** hay que devolver el dinero (se descuenta del efectivo esperado de hoy); si fue con
  **tarjeta o SINPE** el informe indica que hay que reembolsar por el datáfono o por SINPE.
- Para anular hay que tener la caja abierta.

## Inventario
- **Nuevo artículo:** nombre, precio, cantidad. El código de barras es opcional y no se puede repetir.
- **Por unidad o por medida:** los artículos por medida (metro, kilo) aceptan hasta 3 decimales (ej. 2,5 m).
- **Eliminar:** si el artículo ya tiene ventas se **desactiva** (para conservar el historial); si nunca se vendió, se borra.
- **Exportar a Excel / Importar:** use «Exportar» para obtener el CSV, edítelo e impórtelo. Siempre verá una vista previa
  («se crearán 12, se actualizarán 30…») antes de aplicar, y se pide el PIN. Si hay un solo error, no se importa nada.
  ⚠ Si abre el CSV en Excel, la columna `codigo_barras` debe ser **texto** o Excel dañará los códigos largos.

## PIN
Se crea en **Informes y respaldos → Ajustes**. Se pide para: anular ventas, ajustes de caja, importar inventario,
restaurar respaldos y configurar el correo. Tras varios intentos fallidos se bloquea unos minutos.
Si lo olvida, ver «Restablecer el PIN» en `INSTALACION.md`.
