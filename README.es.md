# dex-cex-spread

Servidor MCP que mide la diferencia entre el precio de un token en un DEX y el
mismo token en una casa de cambio centralizada — y **se niega a responder cuando
el contrato del DEX no es el token que se pidió**.

```
Pool del DEX  ──►  control de identidad  ──►  comparación de precio exacto  ──►  costes  ──►  veredicto
```

**Documentación:** [English](README.md) · [Español](README.es.md) · [Русский](README.ru.md)

---

## El problema para el que existe este servidor

Toda herramienta de «diferencial DEX/CEX» parte de un ticker. Un ticker no es un
activo.

El 26 de noviembre de 2026 una búsqueda de `WIF` en DexScreener devolvió 23
contratos distintos, todos llamados WIF, con precios desde `0,00000064 USD` hasta
`0,13 USD`: un rango de 200.000×. El más profundo valía `2.668 USD` y cotizaba el
token a `0,1334 USD`, mientras Binance cotizaba el WIF real a `0,1365 USD`. Una
herramienta ingenua imprime una **oportunidad de 227 pb**. En realidad ese pool es
una copia en Cronos y una orden de `10.000 USD` dentro de él movería el precio
3,75×: la respuesta honesta es **−7.885 pb**.

Por eso este servidor hace tres cosas en un orden fijo, y nunca las reordena:

1. **Resuelve.** Convierte la consulta en una dirección de contrato concreta,
   prefiriendo una fijación verificada, y confirma que el precio del pool coincide
   con el de la casa de cambio dentro de ±25 %.
2. **Rechaza** si no coincide. Una llamada rechazada devuelve los candidatos que
   encontró, para que quien llama vea en qué se convirtió el ticker — y no recibe
   ningún diferencial.
3. **Compara** solo entonces, con el tamaño exacto solicitado, con el impacto de
   precio de producto constante del propio pool y con las comisiones de ambas
   patas descontadas.

Aquí una respuesta equivocada cuesta dinero por dos lados a la vez, así que una
respuesta vacía es el fallo más barato.

---

## Las cinco herramientas

| Herramienta | Qué responde |
|---|---|
| `resolve_token` | ¿Qué contrato es este ticker, en qué cadena, y su precio de pool coincide con el de la casa de cambio? |
| `compare_price` | Para un token: el diferencial en pb en cada casa, con impacto, bruto, neto, dirección y veredicto. |
| `scan_spreads` | La misma comparación sobre una lista de seguimiento, ordenada por pb netos, en una sola ronda. |
| `pool_liquidity` | Todos los pools de un token, del más profundo al menos, con profundidad, volumen 24 h, rotación e impacto a `1k / 10k / 100k / 1M USD`. |
| `list_venues` | Qué casas de cambio están accesibles ahora, cuántos símbolos devuelve cada una y cuáles fallaron. |

Las cinco son de solo lectura (`readOnlyHint`) y de mundo abierto (`openWorldHint`).
Ninguna exige argumentos, así que un host MCP puede listarlas y llamarlas sin
disponer de un esquema propio. Todas devuelven un dict; ninguna lanza excepciones.

Cada nombre de parámetro y cada mensaje están traducidos al inglés, español y ruso,
y las descripciones de las herramientas se envían en el idioma que pida quien
llama — ver [Idiomas](#idiomas).

---

## Instalación

```bash
git clone https://github.com/tordagaz-ops/dex-cex-spread
cd dex-cex-spread
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -e .
```

Python 3.10 o superior. Las únicas dependencias en tiempo de ejecución son `mcp` y
`httpx` (`pydantic` llega con `mcp`), y las instala la línea anterior. La misma
instalación deja un comando `dex-cex-spread` en el PATH, que es el mismo punto de
entrada que `python -m mcp_dex_cex_spread`.

## Ejecución

**stdio** — lo que lanza un host MCP (Claude Desktop, Cursor, Smithery, MCPize):

```bash
python -m mcp_dex_cex_spread
```

```json
{
  "mcpServers": {
    "dex-cex-spread": {
      "command": "C:\\AI\\Bots\\Paid\\dex-cex-spread\\.venv\\Scripts\\python.exe",
      "args": ["-m", "mcp_dex_cex_spread"]
    }
  }
}
```

**HTTP / SSE** — para una instancia compartida:

```bash
MCP_TRANSPORT=http python -m mcp_dex_cex_spread
```

`MCP_TRANSPORT` acepta `stdio` (por defecto), `sse`, `http` y `streamable-http`.

**Docker:**

```bash
docker build -t dex-cex-spread .
docker run --rm -i dex-cex-spread
```

La imagen se ejecuta con un usuario sin privilegios, escucha por stdio por defecto y
no necesita ningún volumen escribible.

---

## Desplegar en Render (gratis)

El repositorio incluye un Blueprint `render.yaml`, así que el servidor funciona en
una URL HTTPS pública sin clave de API, sin tarjeta y sin Docker.

1. Abre el panel de Render y pulsa **New -> Blueprint**
   (<https://dashboard.render.com/blueprints>).
2. Conecta GitHub y da a Render acceso a este repositorio.
3. Selecciona el repositorio y pulsa **Apply**. Render lee `render.yaml`:
   compila con `pip install .`, arranca con `python -m mcp_dex_cex_spread` y comprueba
   `/health`.
4. Cuando termine la primera compilación (2-4 minutos), abre la URL que muestra
   Render: `https://dex-cex-spread.onrender.com`.

Esa página es la vista humana del servidor: enumera todas las herramientas. El
punto de entrada MCP es `https://dex-cex-spread.onrender.com/mcp` (Streamable HTTP), y una
entrada de cliente queda así:

```json
{"mcpServers": {"dex-cex-spread": {"url": "https://dex-cex-spread.onrender.com/mcp"}}}
```

`curl https://dex-cex-spread.onrender.com/health` responde con el número de herramientas, la
forma más rápida de comprobar que el despliegue está vivo.

Notas del plan gratuito: la instancia se duerme tras 15 minutos sin tráfico, así que
la siguiente petición tarda unos 50 segundos; 512 MB son suficientes. Si cambias el
nombre del servicio o añades un dominio, actualiza también `MCP_PUBLIC_HOST` en
`render.yaml`, o la comprobación de Host responderá `421`.

## Cómo llamarlo

**Un ticker que se resuelve con honestidad.** `ETH` está fijado a
`0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2` (WETH) en Ethereum; el pool y la casa
discrepan un 0,03 %, así que el diferencial se informa:

```json
{"query": "ETH", "size_usd": 10000}
```

```json
{
  "status": "resolved",
  "token": {"symbol": "ETH", "identity": "pinned", "chain": "ethereum"},
  "comparisons": [{"venue": "okx", "mid_spread_bps": 3.64, "impact_bps": 3.47,
                   "gross_bps": 0.14, "net_bps": -39.86,
                   "direction": "cex_to_dex", "verdict": "no_edge"}],
  "best": {"venue": "okx", "net_bps": -39.86},
  "verdict": "no_edge"
}
```

**Un ticker que no se resuelve.** Pida `WIF` con una cadena explícita que no tenga
un pool real de WIF y la llamada vuelve `refused`, con los candidatos adjuntos y
ningún número con el que operar:

```json
{
  "status": "refused",
  "refused_because": "identity_mismatch",
  "comparisons": [],
  "candidates": [{"chain": "cronos", "address": "0x25e8...f12f", "price_usd": 0.1334}],
  "notes": ["No se pudo confirmar la identidad, así que no se informa ningún diferencial."]
}
```

**El escaneo de la lista** usa por defecto doce tickers — `BTC, ETH, SOL, PEPE,
LINK, UNI, JUP, WIF, BONK, RAY, DOGE, XRP` — y devuelve una lista ordenada:

```json
{"symbols": "SOL,ETH,BTC", "size_usd": 25000, "limit": 5}
```

**La profundidad** de un token responde a «cuánto puedo mover de verdad»:

```json
{"query": "ETH", "limit": 3}
```

---

## Cómo se construye un número

**Profundidad.** `liquidity.base` de DexScreener está denominado en el token base
del propio pool, así que un pool de memecoin y uno de WETH no se pueden comparar
por ese campo. El servidor valoriza el lado base con el precio del propio token y
toma `depth_usd = min(lado_base_usd, lado_cotizado_usd)`: el lado menor es el que
una ida y vuelta puede usar de verdad. Un pool que cotiza en stablecoin gana los
empates, porque su lado cotizado ya está en dólares.

**Impacto.** Producto constante, con el tamaño solicitado:
`impact_bps ≈ size_usd / quote_side_usd × 10.000`. Se informa a `1k`, `10k`,
`100k` y `1M USD` en `pool_liquidity`, para que quien llama vea dónde deja de
servir un pool en lugar de descubrirlo en la ejecución.

**Bruto y neto.** `gross_bps` es la ida y vuelta *al precio con impacto*, no al
precio medio cotizado: comprar dentro del pool al precio medio de ejecución y
vender al bid de la casa (o al revés). `net_bps = gross_bps − dex_fee_bps −
cex_fee_bps`, 40 pb por defecto (30 + 10). En todas las filas de las tablas de
medición de abajo, `neto = bruto − 40,00`.

**Punto de equilibrio.** `breakeven_usd` es la mayor orden que todavía queda a cero
con las comisiones dadas. Cuando es menor que el tamaño pedido, la operación es
demasiado grande para el pool, no simplemente poco rentable.

**Veredictos.** `capturable_in_theory` (neto > 10 pb), `marginal` (0…10 pb),
`no_edge` (< 0) y `unverified` (identidad no probada: nunca un número).

**Marcas.** `thin_pool` (profundidad por debajo de `min_depth_usd`, 50.000 por
defecto), `not_stable_quoted` (el pool cotiza en un token volátil, así que su
profundidad en dólares es una foto), `wide_venue_spread`, `identity_gap`.

---

## Mediciones

Registradas el 26 de noviembre de 2026 contra las API en vivo; cada cifra de abajo
se puede reproducir desde `_diag/app5_measure.json` en este repositorio.

### La identidad, antes de cualquier diferencial

| Consulta | Contrato | Cadena | Precio del pool | Precio medio del CEX | Desvío | Identidad | Profundidad, USD |
|---|---|---|---|---|---|---|---|
| `PEPE` | `0x6982...1933` | ethereum | 3.481e-06 | 3.4864e-06 | -0.15 % | fijada | 11,526,240 |
| `ETH` | `0xC02a...6Cc2` | ethereum | 1,690.56 | 1,690.04 | +0.03 % | fijada | 17,161,066 |
| `BTC` | `0x2260...C599` | ethereum | 60,651.90 | 60,594.25 | +0.10 % | fijada | 14,804,752 |
| `SOL` | `So1111...1112` | solana | 70.69 | 70.97 | -0.40 % | fijada | 7,166,764 |
| `LINK` | `0x5149...86CA` | ethereum | 9.18 | 9.21 | -0.29 % | fijada | 4,789,215 |
| `UNI` | `0x1f98...F984` | ethereum | 4.63 | 4.64 | -0.23 % | fijada | 1,962,576 |
| `WIF` | `0x25e8...f12f` | cronos | 0.1334 | 0.1365 | -2.27 % | coincide por precio | 2,668 |

Seis fijaciones pasaron la banda de ±25 %, la peor con un 0,40 %. `WIF` no está
fijado: el control cayó al acuerdo de precio y aceptó el pool de Cronos con un
2,27 % — que es exactamente por lo que la columna *profundidad*, y no el ticker,
decide lo que pasa después.

### La comparación, siete tokens, tres casas

| Token | Casa de cambio | Bid | Ask | Diferencial medio, pb | Impacto con 10k USD, pb | Bruto, pb | Neto, pb | Dirección | Veredicto |
|---|---|---|---|---|---|---|---|---|---|
| `SOL` | bybit | 70.98 | 70.99 | -41.56 | 13.92 | 27.07 | -12.93 | DEX→CEX | sin ventaja |
|  | okx | 70.97 | 70.98 | -40.15 | 13.92 | 25.65 | -14.35 | DEX→CEX | sin ventaja |
|  | binance | 70.97 | 70.98 | -40.15 | 13.92 | 25.65 | -14.35 | DEX→CEX | sin ventaja |
| `LINK` | bybit | 9.21 | 9.21 | -28.78 | 16.60 | 11.70 | -28.30 | DEX→CEX | sin ventaja |
|  | binance | 9.20 | 9.21 | -26.62 | 16.60 | 9.53 | -30.47 | DEX→CEX | sin ventaja |
|  | okx | 9.20 | 9.20 | -25.53 | 16.60 | 8.44 | -31.56 | DEX→CEX | sin ventaja |
| `PEPE` | okx | 3.4862e-06 | 3.4866e-06 | -15.49 | 8.67 | 6.26 | -33.74 | DEX→CEX | sin ventaja |
|  | bybit | 3.485e-06 | 3.486e-06 | -12.91 | 8.67 | 2.82 | -37.18 | DEX→CEX | sin ventaja |
|  | binance | 3.48e-06 | 3.49e-06 | -11.48 | 8.67 | -11.53 | -51.53 | DEX→CEX | sin ventaja |
| `BTC` | binance | 60,590.22 | 60,590.23 | 10.18 | 4.03 | 6.14 | -33.86 | CEX→DEX | sin ventaja |
|  | bybit | 60,594.20 | 60,594.30 | 9.51 | 4.03 | 5.47 | -34.53 | CEX→DEX | sin ventaja |
|  | okx | 60,597.40 | 60,597.50 | 8.99 | 4.03 | 4.94 | -35.06 | CEX→DEX | sin ventaja |
| `ETH` | okx | 1,689.94 | 1,689.95 | 3.64 | 3.47 | 0.14 | -39.86 | CEX→DEX | sin ventaja |
|  | binance | 1,689.95 | 1,689.96 | 3.58 | 3.47 | 0.08 | -39.92 | CEX→DEX | sin ventaja |
|  | bybit | 1,690.03 | 1,690.04 | 3.11 | 3.47 | -0.39 | -40.39 | CEX→DEX | sin ventaja |
| `UNI` | okx | 4.64 | 4.64 | -22.63 | 50.95 | -29.20 | -69.20 | DEX→CEX | sin ventaja |
|  | binance | 4.64 | 4.64 | -22.63 | 50.95 | -29.20 | -69.20 | DEX→CEX | sin ventaja |
|  | bybit | 4.64 | 4.64 | -21.55 | 50.95 | -31.35 | -71.35 | DEX→CEX | sin ventaja |
| `WIF` | binance | 0.1365 | 0.1366 | -230.68 | 37,484.56 | -7,845.11 | -7,885.11 | DEX→CEX | sin ventaja |
|  | bybit | 0.1364 | 0.1366 | -227.11 | 37,484.56 | -7,846.69 | -7,886.69 | DEX→CEX | sin ventaja |
|  | okx | 0.1364 | 0.1366 | -227.11 | 37,484.56 | -7,846.69 | -7,886.69 | DEX→CEX | sin ventaja |

Una celda de token vacía continúa el token de la fila anterior.

Los números dicen lo que un operador serio sospecha: en los pares líquidos el
diferencial bruto es de 15–42 pb, los 40 pb de comisiones de ida y vuelta se lo
comen entero, y la mejor fila de todo el barrido — `SOL` en Bybit — acaba igual en
**−12,93 pb**. `WIF` está en la tabla solo como advertencia: el diferencial bruto
marca 227 pb y la respuesta ejecutable es −7.885 pb.

### El escaneo, doce tickers en una llamada

| Token | Casa de cambio | Diferencial medio, pb | Impacto con 10k USD, pb | Neto, pb | Profundidad, USD | Veredicto |
|---|---|---|---|---|---|---|
| `SOL` | bybit | -37.35 | 13.92 | -17.17 | 7,166,764 | sin ventaja |
|  | okx | -37.35 | 13.92 | -17.17 | 7,166,764 | sin ventaja |
|  | binance | -35.94 | 13.92 | -18.58 | 7,166,764 | sin ventaja |
| `LINK` | bybit | -26.08 | 16.60 | -31.56 | 4,789,215 | sin ventaja |
| `BTC` | binance | 12.32 | 4.03 | -31.71 | 14,804,752 | sin ventaja |
|  | bybit | 11.96 | 4.03 | -32.08 | 14,804,752 | sin ventaja |

solicitados 12, tickers distintos comparados 12, filas por casa 35, rechazados 0,
sin cotización 0, truncado sí

El escaneo y la comparación de arriba son llamadas distintas con minutos de
diferencia, así que las cotizaciones se movieron entre ellas; ambas son fotos
honestas, ninguna es una promesa.

### Profundidad de los pools de ETH, del más profundo al menos

| Pool | Cotizado en | Profundidad, USD | Liquidez, USD | Volumen 24h, USD | Rotación | Impacto 1k USD, pb | Impacto 1M USD, pb |
|---|---|---|---|---|---|---|---|
| `uniswap/0x8ad5...e6D8` | USDC | 17,161,066 | 45,939,469 | 9,677,490 | 0.564 | 0.58 | 582.71 |
| `uniswap/0x88e6...5640` | USDC | 12,392,040 | 68,820,862 | 41,969,688 | 3.387 | 0.81 | 806.97 |
| `uniswap/0xB4e1...C9Dc` | USDC | 8,359,774 | 16,719,548 | 883,387 | 0.106 | 1.20 | 1,196.20 |
| `uniswap/0x4e68...Fa36` | USDT | 8,138,808 | 60,316,890 | 17,692,355 | 2.174 | 1.23 | 1,228.68 |
| `uniswap/0x0d4a...1852` | USDT | 6,038,336 | 12,076,672 | 624,144 | 0.103 | 1.66 | 1,656.09 |
| `curve/0xf5f5...6Cc2` | USDT | 3,373,143 | 6,749,169 | 529,530 | 0.157 | 2.96 | 2,962.06 |
| `uniswap/0xA478...eB11` | DAI | 3,189,093 | 6,378,187 | 277,661 | 0.087 | 3.14 | 3,135.69 |
| `metric/0xE9c1...11Da` | USDC | 3,138,069 | 6,276,139 | 21,694,042 | 6.913 | 3.19 | 3,186.67 |

Véase la tercera fila frente a la segunda: `16,7 M USD` de liquidez y `883 mil USD`
de volumen diario es un pool que apenas opera, mientras que el pool de `68,8 M USD`
que tiene detrás movió `42 M USD` en un día. Ordenados solo por `liquidity`
parecerían comparables; ordenados por profundidad y rotación, no lo son.

### Latencia, mediana de tres llamadas en frío

| Llamada | Mediana, ms | Muestras, ms |
|---|---|---|
| `list_venues` | 1,617 | 1,968, 1,617, 1,169 |
| `compare_price` pepe | 1,408 | 1,408, 2,322, 927 |
| `compare_price` eth | 955 | 955, 926, 1,423 |
| `scan_spreads` default | 1,804 | 1,289, 2,038, 1,804 |
| `pool_liquidity` eth | 1,418 | 920, 1,418, 1,619 |
| `resolve_token` wif | 1,446 | 1,671, 1,446, 1,170 |

Un escaneo de doce tickers cuesta una ronda a tres casas más una búsqueda por
ticker, en paralelo: 1,8 s, no doce veces 1,4 s. No hay clave, ni cuenta, ni plan
de límite de peticiones.

### Cobertura

| Casa de cambio | Pares USDT | Conservados | Apalancados descartados | Símbolos |
|---|---|---|---|---|
| bybit | 389 | 389 | 0 | 389 |
| okx | 500 | 498 | 0 | 498 |
| binance | 789 | 531 | 48 | 531 |

El filtro de apalancados merece una nota, porque la implementación obvia está mal.
Buscar `UP`, `DOWN`, `BULL` o `BEAR` como subcadena borra **JUP** (Jupiter), que es
un token real listado en las tres casas. Por eso el filtro solo descarta un símbolo
cuando la marca es un *sufijo* **y** la raíz restante es en sí misma un subyacente
listado — además de los sufijos `3L` / `3S`, que nunca aparecen por accidente.
Efecto medido en Binance: 48 tokens apalancados eliminados, `JUP` conservado en las
tres casas.

### El rechazo, reproducido sin red

estado = `refused`, motivo = `identity_mismatch`, comparaciones = 0, candidatos
mostrados = 1

---

## Lo que se niega a afirmar

- **Ningún diferencial sin identidad.** Una banda de precio de ±25 % o una fijación
  verificada. 1,24× pasa, 1,26× se rechaza; ambas cosas están fijadas por tests.
- **Ninguna liquidez que no se pueda usar.** La profundidad es el lado menor del
  pool, valorizado en dólares, y `pool_liquidity` muestra la curva de impacto en
  lugar de un solo número.
- **Ninguna honestidad derivada del volumen.** Ventas más compras *son* el volumen
  por definición, así que la rotación se informa y no se adorna.
- **Ni clave, ni cartera, ni órdenes.** Las cinco herramientas son de solo lectura.
  Aquí nada ejecuta, firma ni aconseja; el veredicto es aritmética sobre
  cotizaciones públicas.
- **Ningún cero silencioso.** Una memecoin a `2,4e-06` se imprime como `2,4e-06`;
  los precios se formatean con diez dígitos significativos precisamente para que un
  número pequeño nunca se convierta en `0,00`.

## Idiomas

El servidor habla inglés, español y ruso, con inglés por defecto:

```bash
MCP_LOCALE=es python -m mcp_dex_cex_spread
MCP_LOCALE=ru python -m mcp_dex_cex_spread
```

`MCP_LOCALE` acepta también una configuración regional completa como `es-MX` o
`ru-RU`. Se traducen los títulos de las herramientas, las descripciones, las
descripciones de parámetros, todos los mensajes de error y todas las notas; las
claves del JSON no, porque un cliente las analiza. Un valor desconocido o ausente
cae al inglés en lugar de fallar.

## Tests

```bash
pytest              # 155 tests sin red: unidad, herramientas, extremo a extremo
pytest -m live      # 10 tests en vivo contra DexScreener, Bybit, OKX y Binance
```

La suite sin red reproduce una grabación de tres libros spot, una búsqueda por
ticker y ocho pools por contrato fijado. La suite en vivo es opcional y está
excluida por defecto mediante `addopts = "-m 'not live'"`.

## Gratis, y se agradecen las donaciones

Este servidor es gratuito: todas las herramientas se pueden llamar sin pago, sin
registro y sin clave de API. Si te ahorra tiempo o dinero, puedes enviar una
donación -- llega directamente al desarrollador, sin plataforma de por medio.

| Red | Activo | Dirección |
| --- | --- | --- |
| Base | USDC / ETH | `0x832e9e0FC60c35A07cf80846A9eD27aa7cb4F637` |
| Ethereum | ETH | `0x832e9e0FC60c35A07cf80846A9eD27aa7cb4F637` |

Nada en el código depende de las donaciones: sin telemetría, sin comprobación de
licencia, sin demo que caduque. Todo el código está bajo licencia MIT.

## Licencia

MIT. Véase [LICENSE](LICENSE).

---

*Sin relación con DexScreener, Bybit, OKX, Binance ni ningún DEX. Las cotizaciones
son datos públicos, pueden estar obsoletas cuando las lea y no son asesoramiento
financiero.*
