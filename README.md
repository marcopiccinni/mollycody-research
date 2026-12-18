# Molly&Cody Smart Feeder — integrazione via account

Integrazione **Home Assistant** che porta in HA il **M&C Smart Feeder 6L Camera**
(Molly&Cody, white-label Tuya) usando l'**account dell'app Molly&Cody**: eroga,
porzioni, programmazione pasti, ultimo pasto e dati utili. Due parti:

- **Integrazione** (`custom_components/mollycody_feeder/`): eroga/porzioni,
  programmazione (DP 207), sensori, usando le stesse credenziali dell'app.
- **Ricerca / reverse engineering** (`frida/`, `mc_client.py`,
  `tools/extract_keys/`, [`RESEARCH.md`](RESEARCH.md)): come è stato ricavato
  il protocollo e come (ri)estrarre le chiavi se un aggiornamento dell'app le cambia.

> **Chiavi OEM dell'app fuori dal repo.** L'identità dell'app
> (`app_keys.json`: `app_key`, `app_secret`, ecc.) **non** è versionata: è
> **gitignorata** e va tenuta **in locale**. Copia
> [`app_keys.example.json`](custom_components/mollycody_feeder/app_keys.example.json)
> in `app_keys.json` e inserisci i valori estratti con
> [`tools/extract_keys`](tools/extract_keys/README.md). Anche `secrets.env`,
> `session.json` e `captures/` restano fuori da git.

> La variante **Tuya + locale** (feeder sull'app Tuya Smart, senza account né
> chiavi) è l'altro repo, **pubblico**:
> [ha-mollycody-feeder](https://github.com/marcopiccinni/ha-mollycody-feeder).
> I due progetti sono alternativi: installa quello adatto a come è associato il feeder.

## Cosa fa

| | Con questa integrazione (account Molly&Cody) |
|---|---|
| Eroga / porzioni | sì (pulsante *Eroga* e numero *Porzioni*) |
| Programmazione pasti | sì (sensore + servizio `set_meal_plan`) |
| Ultimo pasto / evento | sì (per le automazioni) |
| Erogazione | in rete locale, con ripiego automatico sul cloud Molly&Cody |
| Video | non ancora (vedi *Telecamera*) |

> **Stato.** Erogazione (DP 201 → report DP 206) e programmazione pasti (DP 207) sono **verificate sul feeder reale**. Il video non è ancora disponibile (vedi *Telecamera*).

## Installazione

Serve HA **2025.6+**.

1. Copia `custom_components/mollycody_feeder` in Home Assistant. **Con Samba:**
   scarica il repo (**Code → Download ZIP**, o `git clone`) e copia la cartella in
   `\\homeassistant.local\config\custom_components\`. **Con Terminal & SSH:**

   ```bash
   cd /config && mkdir -p custom_components && \
     git clone https://github.com/marcopiccinni/mollycody-research /tmp/mc && \
     rm -rf custom_components/mollycody_feeder && \
     cp -r /tmp/mc/custom_components/mollycody_feeder custom_components/ && rm -rf /tmp/mc
   ```

2. **(Facoltativo) Chiavi dell'app in locale.** Le chiavi dell'app ora si
   inseriscono **direttamente nel config flow** (vedi *Configurazione*) e vengono
   salvate nella configurazione dell'integrazione. Se preferisci precompilarle, in
   `custom_components/mollycody_feeder/` copia `app_keys.example.json` in
   `app_keys.json` e compila i valori (vedi *Chiavi dell'app*): il form le mostrerà
   già compilate.
3. Riavvia Home Assistant.

## Configurazione

**Impostazioni → Dispositivi e servizi → + Aggiungi integrazione → Molly&Cody Smart Feeder.**
Scegli **App Molly&Cody**, poi:

1. **E-mail** e **password** del tuo account Molly&Cody (lo stesso dell'app sul telefono).
2. **Chiavi dell'app** (`app_key`, `app_secret`, SHA-256 del certificato di firma,
   `bmp_key`, `chKey`): identificano l'app, sono **uguali per tutti** e si estraggono
   con [`tools/extract_keys`](tools/extract_keys) (vedi *Chiavi dell'app*). Se hai
   creato `app_keys.json` in locale sono **già precompilate**. Vengono salvate nella
   configurazione dell'integrazione (non ti servono a ogni avvio).
3. **Prefisso internazionale**: Italia `39`. **Regione**: `Europa`.
4. Scegli il **feeder** dall'elenco. Il campo IP è facoltativo: vuoto = ricerca automatica in rete locale.

La password **non viene salvata**: si conserva solo la sua impronta, per rinnovare la sessione quando scade. La local key del feeder viene recuperata da sola. Puoi tenere l'app sul telefono collegata **insieme** a Home Assistant.

## Entità

| Entità | Cosa fa |
|---|---|
| **Eroga** (pulsante) | fa uscire il cibo, nella quantità di *Porzioni* |
| **Porzioni** (numero) | porzioni usate dal pulsante *Eroga* (1–10) |
| **Programmazione pasti** (sensore) | pasti attivi; negli attributi orari, giorni e porzioni |
| **Pasto 1–6 ora** / **Pasto 1–6 porzioni** | editor della programmazione da UI (porzioni 0 = slot spento) |
| **Pasto erogato** (evento) | a ogni erogazione (programmata / tasto / HA) |
| **Porzioni ultimo pasto**, **Origine ultimo pasto**, **Ultima erogazione** | dettagli dell'ultimo pasto |
| **Esito ultima erogazione** (sensore) | `OK` o `Errore` dall'esito riportato dal feeder (DP 206); codice grezzo negli attributi |
| **Problema erogazione** (binary, *problema*) | acceso se l'ultima erogazione ha riportato un esito diverso da OK (es. inceppamento, serbatoio vuoto) |
| **Porzioni massime** (diagnostica) | porzioni massime per singola erogazione accettate dal feeder (DP 202) |
| **Prossimo pasto programmato**, **Porzioni prossimo pasto** | prossimo pasto previsto dalla programmazione (orario e porzioni) |
| **Cibo erogato oggi** | porzioni erogate oggi, contando **tutti** i pasti: programmati, da tasto, da HA, da app |
| **Cibo previsto oggi** | porzioni che la programmazione prevede per l'intera giornata (attributi: erogate e rimanenti) |
| **Grammi per porzione** (numero, config) | peso di una porzione in grammi (predefinito **10 g**; dipende da crocchette/modello) |
| **Peso ultimo pasto** / **Peso prossimo pasto** | gli stessi dati dell'ultimo e del prossimo pasto, in grammi |
| **Peso erogato oggi** / **Peso previsto oggi** | cibo erogato e previsto oggi, in grammi (porzioni × grammi per porzione) |
| **Movimento rilevato** (evento) | scatta a ogni rilevamento della telecamera (DP 212); attributi: orario e riferimento allo snapshot |
| **Movimento** (binary, *movimento*) | acceso per ~30 s dopo ogni rilevamento, per automazioni e dashboard |
| **Rilevazione movimento** (switch) | attiva/disattiva il rilevamento movimento della telecamera (DP 134) |
| **Programmazione attiva** (switch) | spegnilo per mettere **in pausa** la programmazione senza perderla: salva la tabella e svuota il DP 207; riaccendilo per ripristinarla |
| **Visione notturna** (select) | Automatica / Spenta / Sempre attiva (DP 108) |
| **Sensibilità movimento** (select) | Bassa / Media / Alta (DP 106) |
| **Spia LED** / **Capovolgi immagine** / **Filigrana orario** (switch, config) | impostazioni video della telecamera (DP 101 / 103 / 104) |
| Diagnostica | connessione locale, datapoint grezzi, ultima variazione |

## Erogazione

Dalla pagina del dispositivo: imposta **Porzioni** e premi **Eroga**. Da automazione, azione **`mollycody_feeder.feed`** (`portions` facoltativo):

```yaml
automation:
  - alias: "Colazione cane"
    triggers:
      - trigger: time
        at: "08:00:00"
    actions:
      - action: mollycody_feeder.feed
        data:
          portions: 2
```

Se la rete locale non risponde, il comando passa dal cloud Molly&Cody.

## Programmazione dei pasti

Il feeder eroga **da solo** agli orari della sua programmazione interna, anche a HA spento. Da HA la modifichi in due modi.

### Editor da interfaccia (consigliato)

L'integrazione espone **6 slot pasto**, ognuno con due entità modificabili:

- **Pasto N ora** (entità *ora*) — l'orario del pasto;
- **Pasto N porzioni** (entità *numero*, 0–10) — le porzioni; **0 = slot spento**.

Cambiando un'entità, l'intera programmazione interna (giornaliera) viene riscritta sul feeder. Gli slot si **auto-popolano** leggendo la programmazione attuale del dispositivo. Esempio di card Lovelace:

```yaml
type: entities
title: Programmazione pasti
entities:
  - entity: time.feeder_pasto_1_ora
  - entity: number.feeder_pasto_1_porzioni
  - entity: time.feeder_pasto_2_ora
  - entity: number.feeder_pasto_2_porzioni
  # ...fino a Pasto 6
```

(adatta gli `entity_id` a quelli del tuo feeder). L'editor a slot gestisce pasti **giornalieri**; per pasti su **giorni specifici** usa il servizio qui sotto.

### Servizio (giorni specifici / automazioni)

**`mollycody_feeder.set_meal_plan`** **sostituisce** l'intera programmazione e permette i giorni:

```yaml
action: mollycody_feeder.set_meal_plan
data:
  meals:
    - time: "07:30"
      portions: 2
    - time: "19:00"
      portions: 2
      days: ["mon", "tue", "wed", "thu", "fri"]   # facoltativo, default tutti i giorni
```

> **Un solo "padrone" degli orari.** Modifica la programmazione **o** da HA (editor/servizio) **o** dall'app Molly&Cody, non da entrambi: l'ultimo che scrive vince. E non mettere lo stesso orario sia nella programmazione interna sia in un'automazione `feed`, o il cibo esce due volte.

> ✅ **DP 207 verificato sul feeder reale.** Scrittura, rilettura e resa nell'app (schermata *Schedule*) confermate. Il ciclo *Once* dell'app (una tantum) corrisponde a giorni `00`; l'editor a slot e il servizio scrivono pasti **giornalieri** (`7f`).

## Telecamera

Non ancora disponibile da questa integrazione. La telecamera usa **WebRTC su MQTT**
(Tuya `p2pType 4`, confermato sul dispositivo reale): il piano è renderla una sorgente
**go2rtc**, così da avere in HA video e audio bidirezionale **nativo**. Dettagli e
traccia di reversing in [`RESEARCH.md`](RESEARCH.md). Fino ad allora guarda la
telecamera nell'app Molly&Cody, mentre erogazione e pasti sono in HA.

## Chiavi dell'app

L'identità dell'app (`app_key`, `app_secret`, SHA-256 del certificato, `bmp_key`,
`chKey`) è **uguale per tutti gli utenti** e si estrae con
[`tools/extract_keys`](tools/extract_keys/README.md) (richiede emulatore + Frida; vedi
[`RESEARCH.md`](RESEARCH.md)). `package` e `app_version` sono fissi nell'integrazione.

Due modi per fornirle, equivalenti:

- **Nel config flow** (consigliato): le inserisci quando aggiungi l'integrazione e
  restano salvate nella configurazione dell'entry. Niente file da gestire.
- **File locale** `custom_components/mollycody_feeder/app_keys.json` (**gitignorato**,
  non finisce nel repo): copia `app_keys.example.json` in `app_keys.json` e inserisci i
  valori. Se presente, il config flow le mostra **già precompilate**; è anche il
  fallback per le installazioni fatte prima che il form chiedesse le chiavi.

Se un aggiornamento dell'app cambia le chiavi e l'accesso smette di funzionare,
riestraile e reinseriscile (config flow → *Riconfigura*, oppure aggiorna il file).

## Privacy

- La password non viene salvata: solo la sua impronta.
- La diagnostica oscura local key, sessione ed e-mail.
- `secrets.env`, `session.json` e `captures/` restano fuori da git.

## Test

```bash
python -m pytest        # protocollo, config flow, erogazione, pasti, meal plan
```

## Note

Non affiliato a Molly&Cody né a Tuya. Usa l'API dell'app in modo non ufficiale: può cambiare con gli aggiornamenti. Licenza MIT.
