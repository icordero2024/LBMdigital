# Configurar el envío de informes por Gmail

El programa **funciona sin internet**. El correo solo sirve para enviar informes. Si no hay internet, el informe
queda guardado y se reintenta después («Reintentar envío» en *Informes*).

## 1. Crear una «contraseña de aplicación» en Google
Gmail no acepta la contraseña normal en programas externos.
1. Entre a <https://myaccount.google.com/security> con la cuenta que **enviará** los informes.
2. Active la **verificación en dos pasos** (si no está activa).
3. Busque **«Contraseñas de aplicaciones»** (<https://myaccount.google.com/apppasswords>).
4. Escriba un nombre (por ejemplo «LBM digital») y pulse **Crear**. Google muestra 16 letras. Cópielas.
   (Con espacios o sin ellos, no importa.)

## 2. Configurar en LBM digital
*Informes y respaldos → Ajustes → Correo para enviar informes* (primero debe existir el PIN):
- Servidor: `smtp.gmail.com`   · Puerto: `587`
- Correo que envía: su cuenta de Gmail
- Contraseña de aplicación: las 16 letras
- Enviar los informes a: la dirección que recibirá el informe
- Escriba el PIN y **Guardar configuración**, luego **Enviar correo de prueba**.

## 3. Enviar un informe
Abra el informe (*Informes → Ver informe*) y pulse **Enviar informe por correo**. Se envía un resumen en el cuerpo
del mensaje, el **PDF** completo y, si deja marcada la casilla, el **CSV** con el detalle de ventas.

## Seguridad
- La contraseña se guarda en el **Administrador de credenciales de Windows**, nunca en la base de datos, en el
  código ni en los respaldos. Al pasar a otra computadora hay que configurarla de nuevo.
- Si cree que alguien la conoce, bórrela en la página de Google y cree otra.

## Problemas comunes
| Mensaje | Qué hacer |
|---|---|
| «El correo rechazó el usuario o la contraseña» | Use una contraseña de **aplicación**, no la normal; revise que la verificación en dos pasos esté activa. |
| «No hay conexión a internet…» | Verifique internet. El informe quedó guardado; use «Reintentar envío». |
