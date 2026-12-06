# Turnos

**ES** · [EN](#english)

Agenda de reservas de un club de barrio con tres canchas de fútbol 7 (Club Los Tulipanes, inventado). Los socios reservan por tramos de una hora, mueven y cancelan sus reservas; la administración gestiona bloqueos, socios, precios y descarga un reporte de ocupación. Es un proyecto de demostración: no hay pagos ni correos.

Mensaje de la pantalla: «Elige cancha y hora. Si está libre, es tuya.»

## Qué hace

- **Socio:** entra con correo y contraseña, ve la semana por cancha (08:00 a 23:00), reserva, mueve y cancela. Reglas: no se reserva un horario ocupado, bloqueado o pasado; máximo 3 reservas por semana (lunes a domingo); no se mueve ni se cancela a menos de 2 horas del inicio. Ve sus reservas próximas y pasadas.
- **Administración:** ve todas las reservas (y el nombre de quien reservó en la agenda), crea y quita bloqueos (no deja bloquear un rango con reservas), da de alta, bloquea, restablece clave y da de baja a socios, cambia precios por franja (día hasta las 17:59, noche desde las 18:00) y descarga el reporte `.csv`.
- Estados cuidados: sin reservas, semana completa, choque de horario (otra persona reservó mientras elegías), sesión caducada, cuenta bloqueada, sin permiso, cancelación fuera de plazo, error del servidor con «Reintentar», cargando sin parpadeo, móvil con un día por pantalla y deslizamiento.
- Español e inglés (`?lang=es|en`), claro y oscuro (`?theme=light|dark`). Hora del club: Lima.

## Cómo ejecutarlo

```
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m turnos serve
```

Abrir <http://127.0.0.1:8000/>. Cuentas de prueba (clave `demo1234`): `lucia@tulipanes.test` (socio) y `admin@tulipanes.test` (administrador); `ivan@tulipanes.test` está bloqueado a propósito. La base se crea sola con datos de ejemplo alrededor de la fecha actual.

- Con Docker: `docker build -t turnos . && docker run -p 8000:8000 -v turnos-data:/data turnos`. Con PostgreSQL: `docker compose up --build`.
- Sin servidor: la carpeta `src/turnos/web` es estática. Sin API, la página lo dice («Modo demostración») y usa un servidor simulado en el navegador, con la hora fija.
- `python -m turnos reseed` reinicia la base con los datos de ejemplo.

Variables de entorno: `TURNOS_DATABASE_URL` (por defecto SQLite en `data/turnos.db`; también `postgresql+psycopg://...`), `TURNOS_RESET_HOURS` (reinicia la base de ejemplo cada N horas; por defecto no), `TURNOS_NOW` (hora fija `aaaa-mm-ddThh:mm`, para pruebas), `TURNOS_DEMO_PASSWORD`.

## Cómo evita las dobles reservas

Mirar si el horario está libre y después guardar no basta: dos personas pueden pasar la comprobación a la vez. La garantía está en la base de datos: la tabla `bookings` tiene una restricción única sobre `(court_id, start)`. La segunda inserción falla, la API lo traduce a `409 SLOT_TAKEN` y la pantalla vuelve a cargar la agenda. La comprobación previa solo sirve para dar un mensaje claro. Para el límite semanal, la transacción bloquea la fila del socio (`SELECT ... FOR UPDATE` en PostgreSQL; SQLite serializa las escrituras con `BEGIN IMMEDIATE`) antes de contar.

## API

| Ruta | Qué hace |
|---|---|
| `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/me` | Sesión por cookie (`HttpOnly`, `SameSite=Lax`, `Secure` bajo HTTPS) |
| `GET /api/courts`, `GET /api/availability?court=&from=&to=` | Canchas y tramos (`free`, `booked`, `blocked`, `mine`) |
| `POST /api/bookings`, `GET /api/bookings/mine`, `PATCH`/`DELETE /api/bookings/{id}` | Reservar, listar, mover, cancelar (`SLOT_TAKEN`, `WEEKLY_LIMIT`, `PAST`, `TOO_LATE`) |
| `GET /api/admin/bookings`, `GET`/`POST /api/admin/blocks`, `DELETE /api/admin/blocks/{id}` | Reservas y bloqueos |
| `GET`/`POST`/`PATCH /api/admin/members`, `GET`/`PUT /api/admin/prices`, `GET /api/admin/report.csv` | Socios, precios y reporte |

Los errores son `{"code","message"}`. Los roles se verifican en el servidor en cada petición.

## Cómo está hecho

Python, FastAPI, SQLAlchemy 2, SQLite o PostgreSQL, JavaScript sin framework, Docker y GitHub Actions. Contraseñas con `scrypt` y sal propia; la sesión es un token aleatorio guardado como hash en la base. Bloqueo de intentos de acceso (5 fallos por correo o 20 por IP en 15 minutos). Las peticiones que escriben rechazan orígenes cruzados. Cabeceras de seguridad (CSP, `X-Frame-Options`, `nosniff`). Los CSV neutralizan celdas que empiezan con `=`, `+`, `-` o `@`.

Modelo: `members`, `courts`, `prices`, `bookings` (con `price_cents` fijado al reservar), `blocks`, `sessions`, `login_attempts`.

## Calidad

Verificado: 70 pruebas (98 % de cobertura) sobre autenticación, reglas, mover y cancelar, administración, reporte y reinicio; dos pruebas con servidor real y 16 intentos simultáneos sobre un mismo horario (una sola reserva gana) y sobre el límite semanal; las mismas comprobaciones contra PostgreSQL 16 con `docker compose` (24 peticiones simultáneas sobre un horario: 1 reserva y 23 `409`; 8 sobre el límite semanal: exactamente 3 aceptadas); `ruff`, `bandit` y `gitleaks` sin hallazgos; en navegador real (Chromium) el recorrido completo de socio y administrador, el choque de horario con dos sesiones, la sesión caducada, el bloqueo por intentos y los estados de error, en claro y oscuro, español e inglés, a 1280 y 390 px sin desborde ni errores de consola; imagen Docker construida y respondiendo como usuario no root.

No verificado: CI en GitHub (no está subido); lector de pantalla; despliegue público con muchos usuarios.

## Límites

- No cobra, no envía avisos ni correos (la clave temporal de un socio nuevo se muestra una sola vez al administrador) y solo reserva tramos exactos de una hora.
- Un bloqueo y una reserva creados en el mismo instante no tienen una restricción propia en la base de datos; la comprobación se hace en la misma transacción.
- La base de la demostración se reinicia: lo que se guarde no se conserva. Sin límite de peticiones por IP más allá del bloqueo de acceso.
- Club, socios y precios son inventados.

## Licencia

MIT.

---

## English

Booking schedule for a neighbourhood club with three 7-a-side pitches (Club Los Tulipanes, invented). Members book one-hour slots and move or cancel their bookings; the office manages blocks, members and prices and downloads an occupancy report. It is a demo: no payments, no emails.

**Rules:** no booking a taken, blocked or past slot; at most 3 bookings per week (Monday to Sunday); no moving or cancelling less than 2 hours before the start. Admins can block ranges (refused if bookings exist there), add, block, reset and remove members, change day/night prices (night from 18:00) and download a `.csv` report.

**Run:**

```
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m turnos serve
```

Open <http://127.0.0.1:8000/>. Test accounts (password `demo1234`): `lucia@tulipanes.test` (member), `admin@tulipanes.test` (admin); `ivan@tulipanes.test` is blocked on purpose. Docker: `docker build -t turnos . && docker run -p 8000:8000 -v turnos-data:/data turnos`; with PostgreSQL: `docker compose up --build`. The `src/turnos/web` folder also works as a static site: without the API it says so ("Demo mode") and uses a simulated server in the browser with a fixed clock.

**How double booking is prevented:** checking that a slot is free and then saving is not enough, since two people can pass the check at once. The guarantee lives in the database: `bookings` has a unique constraint on `(court_id, start)`. The second insert fails, the API turns it into `409 SLOT_TAKEN` and the screen reloads the schedule. The earlier check only provides a clear message. For the weekly limit the transaction locks the member row (`SELECT ... FOR UPDATE` on PostgreSQL; SQLite serialises writes with `BEGIN IMMEDIATE`) before counting.

**Built with:** Python, FastAPI, SQLAlchemy 2, SQLite or PostgreSQL, vanilla JavaScript, Docker, GitHub Actions. `scrypt` password hashes with per-user salt; random session token stored hashed; login lockout; cross-origin writes refused; CSP and security headers; CSV formula neutralisation.

**Verified:** 70 tests (98 % coverage), including two live-server tests with 16 simultaneous attempts on one slot (exactly one wins) and on the weekly limit, and the same checks against PostgreSQL 16 via `docker compose` (24 simultaneous requests on one slot: 1 booking and 23 `409`; 8 on the weekly limit: exactly 3 accepted); `ruff`, `bandit`, `gitleaks` clean; full real-browser walkthrough for member and admin, two-session clash, expired session, lockout and error states, light/dark, Spanish/English, at 1280 and 390 px with no horizontal overflow or console errors; Docker image built and answering as a non-root user. **Not verified:** CI on GitHub (not pushed); screen reader; public deployment with many users.

**Limits:** no payments, no notifications or emails, exact one-hour slots only; a block and a booking created at the same instant have no database constraint of their own; the demo database resets; no per-IP rate limit beyond the login lockout; club, members and prices are invented.
