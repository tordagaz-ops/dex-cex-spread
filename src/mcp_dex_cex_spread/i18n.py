"""Every string a caller can read, in three languages, with English as the default.

The three catalogues are kept in one place so a missing translation is a test
failure rather than a silent fallback in production: ``test_unit.py`` asserts that
the key sets are identical, so a key added to ``en`` and forgotten in ``ru``
cannot ship.
"""

from __future__ import annotations

import os
from typing import Any, Iterable

__all__ = ["DEFAULT_LOCALE", "SUPPORTED_LOCALES", "Locale", "detect_locale", "MESSAGES"]

DEFAULT_LOCALE = "en"
SUPPORTED_LOCALES = ("en", "es", "ru")


def _catalogue() -> dict[str, dict[str, str]]:
    en = {
        "server.instructions": (
            "Read-only DEX versus CEX price comparison. Resolves a ticker or a contract "
            "address to the pool that actually holds that asset, quotes it against the "
            "Bybit, OKX and Binance spot books, and reports the spread net of the two taker "
            "fees and of the price impact a constant-product pool charges. Token identity is "
            "checked first: most large DEX/CEX gaps on aggregators are a copycat token with "
            "the same ticker, and those are refused instead of reported. Nothing here places "
            "an order, signs anything, or needs an API key."
        ),
        # -- arguments -----------------------------------------------------
        "param.query": (
            "Ticker such as PEPE, or a contract address. A ticker is treated as a candidate "
            "list, a 0x or Solana address is treated as an identity."
        ),
        "param.chain": (
            "Chain to use, for example ethereum, solana, base, bsc or arbitrum. Leave empty to "
            "let the server pick, or to search every chain for a ticker."
        ),
        "param.symbols": (
            "Tickers to scan, as a list or a comma separated string. Leave empty for the "
            "default watchlist of blue chips and memecoins."
        ),
        "param.size_usd": (
            "Trade size in dollars. It sets the price impact and therefore the break even, so "
            "the same spread can be real at 10,000 and gone at 1,000,000."
        ),
        "param.dex_fee_bps": (
            "DEX fee in basis points that the pool charges on the way in or out. Uniswap v2 "
            "style pools take 30, concentrated liquidity can be lower."
        ),
        "param.cex_fee_bps": (
            "CEX taker fee in basis points for the hedge leg on the exchange."
        ),
        "param.venue": (
            "Restrict to one exchange: bybit, okx or binance. Leave empty to compare against "
            "all of them."
        ),
        "param.min_depth_usd": (
            "Depth below which a pool is flagged as thin. Flagged pools are still reported, "
            "they are just not trusted."
        ),
        "param.limit": "How many rows to return.",
        "param.candidates": (
            "How many alternative contracts to return when a ticker matches several tokens."
        ),
        "param.probe": (
            "Fetch one book from each exchange to prove the venue answers right now. Turn it "
            "off for a faster, offline registry."
        ),
        # -- tools ---------------------------------------------------------
        "tool.resolve_token.title": "Resolve a token to its contract",
        "tool.resolve_token.description": (
            "Given a ticker such as PEPE or a contract address, find the pools that hold it "
            "and decide whether that contract is the same asset the exchanges list. Pinned "
            "addresses are proof; without a pin the only evidence is that the pool trades "
            "within 25% of the centralised price, which is reported as weaker evidence. When "
            "no candidate agrees, the answer is a refusal listing what the copycats quote, "
            "so the reason is auditable instead of silently wrong."
        ),
        "tool.compare_price.title": "Compare DEX and CEX price",
        "tool.compare_price.description": (
            "One token, one size: the best pool price against every centralised book, both "
            "directions round (buy on the DEX and sell at the CEX bid, or the reverse), with "
            "the two taker fees and the constant-product price impact for that size charged "
            "before anything is called an opportunity. Also reports the size at which impact "
            "eats the whole edge, and the naive mid-to-mid spread side by side so the "
            "difference between the two numbers is visible."
        ),
        "tool.scan_spreads.title": "Scan DEX/CEX spreads",
        "tool.scan_spreads.description": (
            "The same comparison over a list of tickers, ranked by net edge, with the rows "
            "that cannot be trusted kept in the answer as refusals rather than dropped. A "
            "scan that returns twelve symbols and eleven refusals is the honest result of "
            "asking about tickers that most aggregators would have turned into a 99.99 % "
            "'opportunity'."
        ),
        "tool.pool_liquidity.title": "Pool liquidity and price impact",
        "tool.pool_liquidity.description": (
            "Every pool this server can see for a token, with real depth (the smaller side, "
            "which cannot be inflated by a token pricing itself), 24 hour volume, the "
            "turnover ratio, and the price impact a constant-product pool would charge at "
            "1k, 10k, 100k and 1M dollars."
        ),
        "tool.list_venues.title": "List venues",
        "tool.list_venues.description": (
            "Which DEX index and which centralised books this server can reach, the chains "
            "the index covers, and with probe a live latency and symbol count per venue."
        ),
        # -- parameters ----------------------------------------------------
        "param.query": "Ticker (PEPE) or contract address (0x… / a Solana mint).",
        "param.chain": (
            "Chain to look on, for example ethereum, solana, base, bsc, arbitrum. Guessed "
            "from the address shape when omitted."
        ),
        "param.limit": "How many rows to return.",
        "param.size_usd": "Trade size in dollars used for the price impact and the net edge.",
        "param.dex_fee_bps": (
            "DEX fee in basis points. DexScreener does not publish the fee tier, so this is "
            "the caller's assumption and it is reported back."
        ),
        "param.cex_fee_bps": "Centralised taker fee in basis points, per leg of the round trip.",
        "param.venue": "Restrict the comparison to one centralised venue.",
        "param.symbols": "Tickers to scan. Defaults to the built-in list of twelve.",
        "param.min_depth_usd": (
            "Below this real pool depth a row is flagged thin: the spread is real but the "
            "pool cannot absorb a trade."
        ),
        "param.probe": "Actually call the venues. false answers from the registry only.",
        # -- errors --------------------------------------------------------
        "err.empty_query": "Give a ticker or a contract address.",
        "err.bad_query": "query must be a string such as PEPE, 0x…, or a Solana mint address.",
        "err.no_pool": (
            "No pool was found for {query} on {chain}. Check the chain, or pass the contract "
            "address instead of the ticker."
        ),
        "err.no_pool_any": (
            "No pool was found for {query}. If it is a token, pass its contract address and "
            "the chain, because the ticker search is a relevance search and does not guarantee "
            "that the asset you mean is in the first page."
        ),
        "err.unknown_venue": "Unknown venue {venue!r}. Available: {available}.",
        "err.unknown_chain": "Unknown chain {chain!r}. Known chains: {available}.",
        "err.invalid_limit": "limit must be a whole number between {low} and {high}.",
        "err.invalid_number": "{field} must be a number, not {value!r}.",
        "err.invalid_size": "size_usd must be a positive number of dollars, not {value!r}.",
        "err.invalid_fee": "{field} must be a number of basis points between 0 and {high}.",
        "err.bad_symbols": "symbols must be a list of tickers or a comma-separated string.",
        "err.no_symbols": "The scan needs at least one ticker.",
        "err.timeout": "The venue did not answer in time.",
        "err.network_error": "Could not reach the venue: {detail}",
        "err.upstream_rejected": "The venue rejected the request: {detail}",
        "err.upstream_unavailable": "The venue is temporarily unavailable: {detail}",
        "err.bad_payload": "The venue answered with something this server cannot read.",
        "err.internal_error": "This server failed while answering ({detail}). Nothing was traded; run the call again.",
        # -- notes ---------------------------------------------------------
        "msg.reason_pinned": (
            "Identity by address: this contract is the one pinned for {symbol}, and it trades "
            "at the centralised price within the tolerance."
        ),
        "msg.reason_price": (
            "Identity by price only: no pinned address for {symbol}, but this contract trades "
            "within {tolerance}% of the centralised price. A copycat can track a price on "
            "purpose, so treat the contract as evidence rather than proof."
        ),
        "msg.reason_mismatch": (
            "Refused: no pool claiming {symbol} trades anywhere near the centralised price. "
            "The usual cause is a copycat token with the same ticker; the candidates and their "
            "prices are listed so the refusal can be checked."
        ),
        "msg.reason_no_reference": (
            "No centralised reference price for {symbol}, so identity cannot be checked and no "
            "spread is computed. That is not an error, it is the missing half of the comparison."
        ),
        "msg.reason_no_pool": (
            "No pool holds this contract on the chain that was searched. The asset may live on "
            "another chain, or may not be traded on a DEX at all."
        ),
        "msg.identity_note": (
            "Identity is checked before any spread is reported because a ticker is not an "
            "asset: on 2026-11-26 a search for WIF returned 23 different contracts all named "
            "WIF, priced from $0.00000064 to $0.13."
        ),
        "msg.impact_model": (
            "Price impact is the constant-product average fill for this size, charged against "
            "the pool side that would be depleted. Concentrated-liquidity pools usually do "
            "better, so the number is an upper bound."
        ),
        "msg.fee_default": (
            "DEX fee {dex_fee_bps} bps and CEX taker {cex_fee_bps} bps were charged. The index "
            "does not publish the pool fee tier, so the DEX side is an assumption you can "
            "override."
        ),
        "msg.round_trip": (
            "Both directions are shown because only one of them can pay: buying on the DEX "
            "fills above the pool mid, selling into the pool fills below it."
        ),
        "msg.breakeven_zero": (
            "No size pays: the edge does not cover the two taker fees even at zero impact."
        ),
        "msg.breakeven": (
            "Above about {breakeven} USD of size the price impact alone cancels the edge."
        ),
        "msg.unlisted": (
            "{symbol} has no USDT spot pair on the venues that answered, so there is no "
            "centralised leg to compare against."
        ),
        "msg.one_venue": "Only one centralised venue answered; the others failed or were filtered.",
        "msg.no_venues": "None of the centralised venues answered, so no CEX leg is available.",
        "msg.thin_pool": (
            "Real pool depth is {depth} USD, below the {min_depth} USD floor this request set: "
            "the spread may exist but the pool cannot absorb the trade."
        ),
        "msg.wide_spread": (
            "A mid-to-mid gap above 25% is almost never arbitrage: it is a different token, a "
            "delisted pool, or a quote that nobody can trade."
        ),
        "msg.not_stable_quoted": (
            "The pool is not quoted in a stablecoin, so reaching it costs a second swap that "
            "this comparison does not charge."
        ),
        "msg.no_volume": "The pool has no 24 hour volume: its quoted price is untested.",
        "msg.too_many_symbols": (
            "A scan takes at most {max} tickers, so only the first {max} of the {asked} "
            "requested were used."
        ),
        "msg.scan_empty": (
            "Nothing in the list could be compared: every ticker was either absent from the "
            "centralised books or refused as a different asset."
        ),
        "msg.scan_summary": (
            "{compared} of {total} tickers produced a comparison, {refused} were refused on "
            "identity and {unlisted} have no centralised pair."
        ),
        "msg.dex_aggregator": (
            "The DEX side is DexScreener, an index over many exchanges, which is why it is "
            "queried by chain rather than by exchange name."
        ),
        "msg.probe_skipped": "probe=false: no venue was called.",
        "msg.pinned_evidence": (
            "Pinned addresses were verified on {date} by comparing their best pool price with "
            "the centralised price; the measured gap is recorded with each pin."
        ),
        "msg.verdict_capturable": (
            "The edge survives both taker fees and the price impact at this size. It is still not "
            "advice: the fill you get depends on the real state of the pool at the moment you trade."
        ),
        "msg.verdict_marginal": (
            "The edge is positive but thin: it barely covers the two fees plus the impact, so a "
            "small move in either price removes it."
        ),
        "msg.verdict_none": (
            "No direction pays at this size: the fees and the price impact together cost more "
            "than the gap."
        ),
        "msg.verdict_unverified": (
            "The identity of the pool was not confirmed, so no spread is claimed. Read the "
            "refusal before reading the numbers."
        ),
    }

    es = {
        "server.instructions": (
            "Comparación de precios DEX frente a CEX, de solo lectura. Resuelve un ticker o la "
            "dirección de un contrato al pool que realmente tiene ese activo, lo cotiza contra "
            "los libros spot de Bybit, OKX y Binance, e informa el diferencial neto de las dos "
            "comisiones taker y del impacto de precio que cobra un pool de producto constante. "
            "La identidad del token se comprueba primero: casi todos los grandes diferenciales "
            "que muestran los agregadores son un token imitador con el mismo ticker, y esos se "
            "rechazan en lugar de informarse. Nada de esto envía órdenes, firma nada ni necesita "
            "clave de API."
        ),
        "tool.resolve_token.title": "Resolver un token a su contrato",
        "tool.resolve_token.description": (
            "Dado un ticker como PEPE o la dirección de un contrato, encuentra los pools que lo "
            "tienen y decide si ese contrato es el mismo activo que listan las casas de cambio. "
            "Una dirección fijada es prueba; sin ella la única evidencia es que el pool cotiza "
            "dentro del 25 % del precio centralizado, y se informa como evidencia más débil. "
            "Cuando ningún candidato coincide, la respuesta es un rechazo que enumera lo que "
            "cotizan los imitadores, para que la razón sea auditable y no silenciosamente errónea."
        ),
        # -- argumentos ----------------------------------------------------
        "param.query": (
            "Ticker como PEPE, o la dirección de un contrato. Un ticker se trata como lista de "
            "candidatos; una dirección 0x o de Solana se trata como identidad."
        ),
        "param.chain": (
            "Cadena a usar, por ejemplo ethereum, solana, base, bsc o arbitrum. Déjalo vacío "
            "para que el servidor elija, o para buscar un ticker en todas las cadenas."
        ),
        "param.symbols": (
            "Tickers a escanear, como lista o como cadena separada por comas. Déjalo vacío para "
            "la lista por defecto de valores establecidos y memecoins."
        ),
        "param.size_usd": (
            "Tamaño de la operación en dólares. Fija el impacto de precio y por lo tanto el "
            "punto de equilibrio: el mismo diferencial puede ser real con 10.000 y desaparecer "
            "con 1.000.000."
        ),
        "param.dex_fee_bps": (
            "Comisión del DEX en puntos básicos que el pool cobra al entrar o salir. Los pools "
            "estilo Uniswap v2 cobran 30; la liquidez concentrada puede cobrar menos."
        ),
        "param.cex_fee_bps": (
            "Comisión taker del CEX en puntos básicos para la pata de cobertura en la casa de "
            "cambio."
        ),
        "param.venue": (
            "Limitar a una sola casa de cambio: bybit, okx o binance. Déjalo vacío para "
            "comparar contra todas."
        ),
        "param.min_depth_usd": (
            "Profundidad por debajo de la cual un pool se marca como fino. Los pools marcados "
            "se siguen informando, simplemente no se confía en ellos."
        ),
        "param.limit": "Cuántas filas devolver.",
        "param.candidates": (
            "Cuántos contratos alternativos devolver cuando un ticker coincide con varios tokens."
        ),
        "param.probe": (
            "Pedir un libro a cada casa de cambio para probar que la fuente responde ahora "
            "mismo. Desactívalo para un registro más rápido y sin red."
        ),
        "tool.compare_price.title": "Comparar precio DEX y CEX",
        "tool.compare_price.description": (
            "Un token, un tamaño: el precio del mejor pool contra cada libro centralizado, en "
            "los dos sentidos (comprar en el DEX y vender al bid de la CEX, o al revés), con las "
            "dos comisiones taker y el impacto de precio de producto constante para ese tamaño "
            "cobrados antes de llamar oportunidad a nada. También informa el tamaño en el que el "
            "impacto se come todo el margen, y el diferencial ingenuo de medio a medio al lado, "
            "para que se vea la diferencia entre los dos números."
        ),
        "tool.scan_spreads.title": "Escanear diferenciales DEX/CEX",
        "tool.scan_spreads.description": (
            "La misma comparación sobre una lista de tickers, ordenada por margen neto, con las "
            "filas que no se pueden creer conservadas como rechazos en lugar de eliminadas. Un "
            "escaneo que devuelve doce símbolos y once rechazos es el resultado honesto de "
            "preguntar por tickers que casi cualquier agregador habría convertido en una "
            "«oportunidad» del 99.99 %."
        ),
        "tool.pool_liquidity.title": "Liquidez del pool e impacto de precio",
        "tool.pool_liquidity.description": (
            "Todos los pools que este servidor ve para un token, con profundidad real (el lado "
            "menor, que no se puede inflar con un token que se pone precio a sí mismo), volumen "
            "de 24 horas, la relación de rotación y el impacto de precio que cobraría un pool de "
            "producto constante con 1k, 10k, 100k y 1M de dólares."
        ),
        "tool.list_venues.title": "Listar venues",
        "tool.list_venues.description": (
            "Qué índice DEX y qué libros centralizados alcanza este servidor, las cadenas que "
            "cubre el índice y, con probe, una latencia en vivo y el número de símbolos por venue."
        ),
        "param.query": "Ticker (PEPE) o dirección de contrato (0x… / un mint de Solana).",
        "param.chain": (
            "Cadena donde buscar: ethereum, solana, base, bsc, arbitrum. Se deduce de la forma "
            "de la dirección cuando se omite."
        ),
        "param.limit": "Cuántas filas devolver.",
        "param.size_usd": "Tamaño de la operación en dólares para el impacto y el margen neto.",
        "param.dex_fee_bps": (
            "Comisión del DEX en puntos básicos. DexScreener no publica el nivel de comisión del "
            "pool, así que es un supuesto del llamante y se devuelve en la respuesta."
        ),
        "param.cex_fee_bps": "Comisión taker centralizada en puntos básicos, por tramo del viaje.",
        "param.venue": "Restringir la comparación a un solo venue centralizado.",
        "param.symbols": "Tickers a escanear. Por defecto, la lista integrada de doce.",
        "param.min_depth_usd": (
            "Por debajo de esta profundidad real el pool se marca como fino: el diferencial "
            "existe pero el pool no absorbe la operación."
        ),
        "param.probe": "Llamar de verdad a los venues. false responde solo desde el registro.",
        "err.empty_query": "Indica un ticker o una dirección de contrato.",
        "err.bad_query": "query debe ser texto como PEPE, 0x…, o un mint de Solana.",
        "err.no_pool": (
            "No se encontró ningún pool para {query} en {chain}. Revisa la cadena o pasa la "
            "dirección del contrato en lugar del ticker."
        ),
        "err.no_pool_any": (
            "No se encontró ningún pool para {query}. Si es un token, pasa su dirección de "
            "contrato y la cadena: la búsqueda por ticker es de relevancia y no garantiza que el "
            "activo esté en la primera página."
        ),
        "err.unknown_venue": "Venue desconocido {venue!r}. Disponibles: {available}.",
        "err.unknown_chain": "Cadena desconocida {chain!r}. Conocidas: {available}.",
        "err.invalid_limit": "limit debe ser un número entero entre {low} y {high}.",
        "err.invalid_number": "{field} debe ser un número, no {value!r}.",
        "err.invalid_size": "size_usd debe ser una cantidad de dólares positiva, no {value!r}.",
        "err.invalid_fee": "{field} debe ser un número de puntos básicos entre 0 y {high}.",
        "err.bad_symbols": "symbols debe ser una lista de tickers o texto separado por comas.",
        "err.no_symbols": "El escaneo necesita al menos un ticker.",
        "err.timeout": "El venue no respondió a tiempo.",
        "err.network_error": "No se pudo contactar con el venue: {detail}",
        "err.upstream_rejected": "El venue rechazó la petición: {detail}",
        "err.upstream_unavailable": "El venue no está disponible ahora: {detail}",
        "err.bad_payload": "El venue respondió algo que este servidor no puede leer.",
        "err.internal_error": "Este servidor falló al responder ({detail}). No se operó nada; repite la llamada.",
        "msg.reason_pinned": (
            "Identidad por dirección: este contrato es el fijado para {symbol} y cotiza al "
            "precio centralizado dentro de la tolerancia."
        ),
        "msg.reason_price": (
            "Identidad solo por precio: no hay dirección fijada para {symbol}, pero este "
            "contrato cotiza dentro del {tolerance} % del precio centralizado. Un imitador puede "
            "seguir un precio a propósito, así que trátalo como evidencia, no como prueba."
        ),
        "msg.reason_mismatch": (
            "Rechazado: ningún pool que dice ser {symbol} cotiza cerca del precio centralizado. "
            "La causa habitual es un token imitador con el mismo ticker; los candidatos y sus "
            "precios van en la respuesta para poder comprobar el rechazo."
        ),
        "msg.reason_no_reference": (
            "No hay precio centralizado de referencia para {symbol}, así que la identidad no se "
            "puede comprobar y no se calcula diferencial. No es un error: es la mitad que falta."
        ),
        "msg.reason_no_pool": (
            "Ningún pool tiene este contrato en la cadena buscada. El activo puede estar en otra "
            "cadena o no cotizar en ningún DEX."
        ),
        "msg.identity_note": (
            "La identidad se comprueba antes de informar cualquier diferencial porque un ticker "
            "no es un activo: el 2026-11-26 una búsqueda de WIF devolvió 23 contratos distintos "
            "llamados todos WIF, con precios desde 0.00000064 USD hasta 0.13 USD."
        ),
        "msg.impact_model": (
            "El impacto es el precio medio de llenado de producto constante para este tamaño, "
            "cobrado contra el lado del pool que se agotaría. Los pools de liquidez concentrada "
            "suelen hacerlo mejor, así que la cifra es una cota superior."
        ),
        "msg.fee_default": (
            "Se cobraron {dex_fee_bps} bps de DEX y {cex_fee_bps} bps de taker centralizado. El "
            "índice no publica el nivel de comisión del pool, así que el lado DEX es un supuesto "
            "que puedes cambiar."
        ),
        "msg.round_trip": (
            "Se muestran los dos sentidos porque solo uno puede pagar: comprar en el DEX llena "
            "por encima del medio del pool y vender en el pool llena por debajo."
        ),
        "msg.breakeven_zero": (
            "Ningún tamaño paga: el margen no cubre las dos comisiones taker ni con impacto cero."
        ),
        "msg.breakeven": (
            "Por encima de unos {breakeven} USD el impacto de precio se come todo el margen."
        ),
        "msg.unlisted": (
            "{symbol} no tiene par spot con USDT en los venues que respondieron, así que no hay "
            "tramo centralizado con el que comparar."
        ),
        "msg.one_venue": "Solo respondió un venue centralizado; los demás fallaron o se filtraron.",
        "msg.no_venues": "Ningún venue centralizado respondió, así que no hay tramo CEX.",
        "msg.thin_pool": (
            "La profundidad real del pool es {depth} USD, por debajo del suelo de {min_depth} USD "
            "de esta petición: el diferencial puede existir pero el pool no absorbe la operación."
        ),
        "msg.wide_spread": (
            "Un hueco de medio a medio por encima del 25 % casi nunca es arbitraje: es otro "
            "token, un pool abandonado o una cotización que nadie puede operar."
        ),
        "msg.not_stable_quoted": (
            "El pool no está cotizado en una stablecoin, así que llegar a él cuesta un segundo "
            "swap que esta comparación no cobra."
        ),
        "msg.no_volume": "El pool no tiene volumen de 24 horas: su precio no está probado.",
        "msg.too_many_symbols": (
            "Un escaneo admite como máximo {max} tickers, así que solo se usaron los primeros "
            "{max} de los {asked} pedidos."
        ),
        "msg.scan_empty": (
            "No se pudo comparar nada de la lista: cada ticker faltaba en los libros "
            "centralizados o fue rechazado por ser otro activo."
        ),
        "msg.scan_summary": (
            "{compared} de {total} tickers dieron una comparación, {refused} se rechazaron por "
            "identidad y {unlisted} no tienen par centralizado."
        ),
        "msg.dex_aggregator": (
            "El lado DEX es DexScreener, un índice sobre muchas casas de cambio, y por eso se "
            "consulta por cadena y no por nombre de exchange."
        ),
        "msg.probe_skipped": "probe=false: no se llamó a ningún venue.",
        "msg.pinned_evidence": (
            "Las direcciones fijadas se verificaron el {date} comparando el precio de su mejor "
            "pool con el precio centralizado; la diferencia medida va con cada pin."
        ),
        "msg.verdict_capturable": (
            "El margen supera las dos comisiones taker y el impacto de precio para este tamaño. "
            "Aun así no es una recomendación: la ejecución que obtengas depende del estado real "
            "del pool en el momento de operar."
        ),
        "msg.verdict_marginal": (
            "El margen es positivo pero fino: apenas cubre las dos comisiones más el impacto, así "
            "que un pequeño movimiento en cualquiera de los dos precios lo elimina."
        ),
        "msg.verdict_none": (
            "Ninguna dirección es rentable con este tamaño: entre las comisiones y el impacto de "
            "precio se paga más que la diferencia."
        ),
        "msg.verdict_unverified": (
            "No se confirmó la identidad del pool, así que no se declara ningún diferencial. Lee "
            "primero el rechazo."
        ),
    }

    ru = {
        "server.instructions": (
            "Сравнение цен DEX и CEX, только чтение. Находит по тикеру или адресу контракта пул, "
            "в котором действительно лежит этот актив, котирует его против спотовых книг Bybit, "
            "OKX и Binance и показывает спред за вычетом двух taker-комиссий и ценового влияния, "
            "которое берёт пул постоянного произведения. Сначала проверяется идентичность "
            "токена: почти все крупные разрывы DEX/CEX на агрегаторах — это копия с тем же "
            "тикером, и такие строки отклоняются, а не выдаются как возможность. Ничего здесь не "
            "выставляет ордера, не подписывает и не требует ключа API."
        ),
        # -- аргументы -----------------------------------------------------
        "param.query": (
            "Тикер, например PEPE, или адрес контракта. Тикер считается списком кандидатов, "
            "а адрес 0x или Solana — идентичностью."
        ),
        "param.chain": (
            "Сеть, например ethereum, solana, base, bsc или arbitrum. Оставьте пустым, чтобы "
            "сервер выбрал сам или искал тикер во всех сетях."
        ),
        "param.symbols": (
            "Тикеры для сканирования: списком или строкой через запятую. Оставьте пустым для "
            "списка по умолчанию из крупных монет и мемкоинов."
        ),
        "param.size_usd": (
            "Размер сделки в долларах. Он задаёт ценовое влияние, а значит и точку "
            "безубыточности: один и тот же спред может быть реальным на 10 000 и исчезнуть "
            "на 1 000 000."
        ),
        "param.dex_fee_bps": (
            "Комиссия DEX в базисных пунктах, которую берёт пул на входе или выходе. Пулы "
            "стиля Uniswap v2 берут 30; концентрированная ликвидность может брать меньше."
        ),
        "param.cex_fee_bps": (
            "Комиссия taker на бирже в базисных пунктах для хеджирующей ноги."
        ),
        "param.venue": (
            "Ограничить одной биржей: bybit, okx или binance. Оставьте пустым, чтобы "
            "сравнивать со всеми."
        ),
        "param.min_depth_usd": (
            "Глубина, ниже которой пул помечается как тонкий. Помеченные пулы всё равно "
            "показываются, им просто не доверяют."
        ),
        "param.limit": "Сколько строк вернуть.",
        "param.candidates": (
            "Сколько альтернативных контрактов вернуть, если тикер совпал с несколькими "
            "токенами."
        ),
        "param.probe": (
            "Запросить по одному стакану с каждой биржи, чтобы доказать, что источник "
            "отвечает прямо сейчас. Отключите для более быстрого реестра без сети."
        ),
        "tool.resolve_token.title": "Найти контракт по токену",
        "tool.resolve_token.description": (
            "По тикеру вроде PEPE или адресу контракта находит пулы, где он лежит, и решает, "
            "тот ли это актив, который листят биржи. Закреплённый адрес — доказательство; без "
            "него единственное свидетельство — что пул торгуется в пределах 25 % от "
            "централизованной цены, и это честно помечается как более слабое. Если ни один "
            "кандидат не сходится, ответ — отказ со списком того, что котируют копии, чтобы "
            "причину можно было проверить, а не принять на веру."
        ),
        "tool.compare_price.title": "Сравнить цены DEX и CEX",
        "tool.compare_price.description": (
            "Один токен, один размер: цена лучшего пула против каждой централизованной книги, "
            "в обе стороны (купить на DEX и продать по bid на CEX, или наоборот), с двумя "
            "taker-комиссиями и влиянием цены по модели постоянного произведения для этого "
            "размера — до того, как что-то назвать возможностью. Тут же размер, на котором "
            "влияние съедает весь перевес, и наивный спред по середине, чтобы разницу между "
            "этими числами было видно."
        ),
        "tool.scan_spreads.title": "Сканировать спреды DEX/CEX",
        "tool.scan_spreads.description": (
            "То же сравнение по списку тикеров с сортировкой по чистому перевесу, причём "
            "строки, которым нельзя верить, остаются в ответе как отказы, а не исчезают. Скан, "
            "который вернул двенадцать символов и одиннадцать отказов, — честный результат "
            "вопроса о тикерах, которые почти любой агрегатор превратил бы в «возможность» "
            "в 99.99 %."
        ),
        "tool.pool_liquidity.title": "Ликвидность пула и влияние на цену",
        "tool.pool_liquidity.description": (
            "Все пулы, которые сервер видит для токена: реальная глубина (меньшая сторона, "
            "которую нельзя раздуть токеном, назначающим себе цену), объём за 24 часа, "
            "отношение оборота к глубине и влияние на цену по модели постоянного произведения "
            "для 1k, 10k, 100k и 1M долларов."
        ),
        "tool.list_venues.title": "Список площадок",
        "tool.list_venues.description": (
            "Какой индекс DEX и какие централизованные книги доступны серверу, какие сети "
            "покрывает индекс и, с probe, живая задержка и число символов по каждой площадке."
        ),
        "param.query": "Тикер (PEPE) или адрес контракта (0x… / mint в Solana).",
        "param.chain": (
            "Сеть для поиска: ethereum, solana, base, bsc, arbitrum. Если не указана, "
            "определяется по виду адреса."
        ),
        "param.limit": "Сколько строк вернуть.",
        "param.size_usd": "Размер сделки в долларах для влияния на цену и чистого перевеса.",
        "param.dex_fee_bps": (
            "Комиссия DEX в базисных пунктах. DexScreener не публикует уровень комиссии пула, "
            "так что это допущение вызывающего, и оно возвращается в ответе."
        ),
        "param.cex_fee_bps": "Taker-комиссия биржи в базисных пунктах, на каждую сторону круга.",
        "param.venue": "Ограничить сравнение одной централизованной площадкой.",
        "param.symbols": "Тикеры для скана. По умолчанию встроенный список из двенадцати.",
        "param.min_depth_usd": (
            "Ниже этой реальной глубины строка помечается как тонкая: спред есть, но пул не "
            "переварит сделку."
        ),
        "param.probe": "Действительно обращаться к площадкам. false — ответ только из реестра.",
        "err.empty_query": "Укажите тикер или адрес контракта.",
        "err.bad_query": "query должен быть строкой вроде PEPE, 0x… или адреса mint в Solana.",
        "err.no_pool": (
            "Для {query} в сети {chain} пулов не найдено. Проверьте сеть или передайте адрес "
            "контракта вместо тикера."
        ),
        "err.no_pool_any": (
            "Для {query} пулов не найдено. Если это токен, передайте адрес контракта и сеть: "
            "поиск по тикеру ранжирует по релевантности и не гарантирует, что нужный актив "
            "окажется на первой странице."
        ),
        "err.unknown_venue": "Неизвестная площадка {venue!r}. Доступны: {available}.",
        "err.unknown_chain": "Неизвестная сеть {chain!r}. Известные: {available}.",
        "err.invalid_limit": "limit должен быть целым числом от {low} до {high}.",
        "err.invalid_number": "{field} должен быть числом, а не {value!r}.",
        "err.invalid_size": "size_usd должен быть положительной суммой в долларах, а не {value!r}.",
        "err.invalid_fee": "{field} должен быть числом базисных пунктов от 0 до {high}.",
        "err.bad_symbols": "symbols должен быть списком тикеров или строкой через запятую.",
        "err.no_symbols": "Для скана нужен хотя бы один тикер.",
        "err.timeout": "Площадка не ответила вовремя.",
        "err.network_error": "Не удалось связаться с площадкой: {detail}",
        "err.upstream_rejected": "Площадка отклонила запрос: {detail}",
        "err.upstream_unavailable": "Площадка временно недоступна: {detail}",
        "err.bad_payload": "Площадка ответила тем, что этот сервер не может прочитать.",
        "err.internal_error": "Сервер дал сбой при ответе ({detail}). Ничего не совершено; повторите вызов.",
        "msg.reason_pinned": (
            "Идентичность по адресу: этот контракт закреплён за {symbol} и торгуется по "
            "централизованной цене в пределах допуска."
        ),
        "msg.reason_price": (
            "Идентичность только по цене: для {symbol} нет закреплённого адреса, но этот "
            "контракт торгуется в пределах {tolerance} % от централизованной цены. Копия может "
            "специально держать цену, поэтому это свидетельство, а не доказательство."
        ),
        "msg.reason_mismatch": (
            "Отказ: ни один пул, называющий себя {symbol}, не торгуется рядом с "
            "централизованной ценой. Обычная причина — копия токена с тем же тикером; "
            "кандидаты и их цены перечислены, чтобы отказ можно было проверить."
        ),
        "msg.reason_no_reference": (
            "Централизованной цены для {symbol} нет, поэтому идентичность проверить нельзя и "
            "спред не считается. Это не ошибка, а недостающая половина сравнения."
        ),
        "msg.reason_no_pool": (
            "Ни в одном пуле этой сети контракта нет. Актив может жить в другой сети или "
            "вообще не торговаться на DEX."
        ),
        "msg.identity_note": (
            "Идентичность проверяется до того, как показан спред, потому что тикер — не актив: "
            "2026-11-26 запрос WIF вернул 23 разных контракта с именем WIF и ценами от "
            "0.00000064 USD до 0.13 USD."
        ),
        "msg.impact_model": (
            "Влияние на цену — средняя цена исполнения по модели постоянного произведения для "
            "этого размера, против той стороны пула, которая будет исчерпана. Пулы с "
            "концентрированной ликвидностью обычно дают лучше, так что это верхняя оценка."
        ),
        "msg.fee_default": (
            "Учтены {dex_fee_bps} б.п. DEX и {cex_fee_bps} б.п. taker-комиссии биржи. Индекс не "
            "публикует уровень комиссии пула, поэтому сторона DEX — допущение, которое можно "
            "переопределить."
        ),
        "msg.round_trip": (
            "Показаны оба направления, потому что платить может только одно: покупка на DEX "
            "исполняется выше середины пула, продажа в пул — ниже."
        ),
        "msg.breakeven_zero": (
            "Ни один размер не окупается: перевес не покрывает две taker-комиссии даже при "
            "нулевом влиянии."
        ),
        "msg.breakeven": (
            "Примерно выше {breakeven} USD влияния цены одного хватает, чтобы съесть весь перевес."
        ),
        "msg.unlisted": (
            "У {symbol} нет спотовой пары к USDT на ответивших площадках, поэтому "
            "централизованной стороны для сравнения нет."
        ),
        "msg.one_venue": "Ответила только одна централизованная площадка; остальные упали или отсеяны.",
        "msg.no_venues": "Ни одна централизованная площадка не ответила, поэтому стороны CEX нет.",
        "msg.thin_pool": (
            "Реальная глубина пула {depth} USD — ниже порога {min_depth} USD из этого запроса: "
            "спред может быть, но пул не переварит сделку."
        ),
        "msg.wide_spread": (
            "Разрыв по середине выше 25 % почти никогда не арбитраж: это другой токен, "
            "брошенный пул или котировка, которую никто не может исполнить."
        ),
        "msg.not_stable_quoted": (
            "Пул котируется не в стейблкоине, поэтому добраться до него стоит второго обмена, "
            "который это сравнение не учитывает."
        ),
        "msg.no_volume": "У пула нет объёма за 24 часа: его цена не проверена.",
        "msg.too_many_symbols": (
            "Одно сканирование принимает не более {max} тикеров, поэтому взяты только первые "
            "{max} из {asked} запрошенных."
        ),
        "msg.scan_empty": (
            "Сравнить не удалось ничего из списка: каждого тикера не было в централизованных "
            "книгах, либо он отклонён как другой актив."
        ),
        "msg.scan_summary": (
            "{compared} из {total} тикеров дали сравнение, {refused} отклонены по идентичности, "
            "{unlisted} не имеют централизованной пары."
        ),
        "msg.dex_aggregator": (
            "Сторона DEX — это DexScreener, индекс по многим биржам, поэтому запрос идёт по сети, "
            "а не по имени биржи."
        ),
        "msg.probe_skipped": "probe=false: обращений к площадкам не было.",
        "msg.pinned_evidence": (
            "Закреплённые адреса проверены {date} сравнением цены лучшего пула с "
            "централизованной ценой; измеренный разрыв записан вместе с каждым адресом."
        ),
        "msg.verdict_capturable": (
            "Преимущество переживает обе тейкерские комиссии и влияние цены при таком размере. "
            "Это по-прежнему не рекомендация: фактическое исполнение зависит от реального "
            "состояния пула в момент сделки."
        ),
        "msg.verdict_marginal": (
            "Преимущество положительное, но тонкое: оно едва покрывает две комиссии и влияние "
            "цены, поэтому небольшое движение любой из цен его стирает."
        ),
        "msg.verdict_none": (
            "Ни одно направление при таком размере не окупается: комиссии и влияние цены "
            "вместе дороже разрыва."
        ),
        "msg.verdict_unverified": (
            "Идентичность пула не подтверждена, поэтому разрыв не заявляется. Сначала "
            "прочитайте отказ."
        ),
    }

    return {"en": en, "es": es, "ru": ru}


MESSAGES: dict[str, dict[str, str]] = _catalogue()


def detect_locale(candidates: Iterable[Any] | Any | None = None) -> str:
    """Pick the first supported locale among the candidates, else English.

    A bare string is one candidate, not a sequence of characters.
    """
    if candidates is None:
        candidates = [os.getenv("MCP_LOCALE")]
    elif isinstance(candidates, (str, bytes)):
        candidates = [candidates]
    for candidate in candidates:
        if not isinstance(candidate, str):
            continue
        text = candidate.strip().lower().replace("_", "-")
        if not text:
            continue
        base = text.split("-")[0]
        if base in SUPPORTED_LOCALES:
            return base
    return DEFAULT_LOCALE


class Locale:
    """A resolved locale with a lookup that cannot fail."""

    def __init__(self, code: str | None = None) -> None:
        self.code = detect_locale(code)
        self._table = MESSAGES[self.code]
        self._fallback = MESSAGES[DEFAULT_LOCALE]

    def t(self, key: str, **kwargs: Any) -> str:
        template = self._table.get(key)
        if template is None:
            template = self._fallback.get(key, key)
        if not kwargs:
            return template
        try:
            return template.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            # A template that lost a placeholder must not take the tool down with it.
            return template
