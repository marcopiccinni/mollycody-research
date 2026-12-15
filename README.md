# Molly&Cody Smart Feeder — integrazione via account (repo privato)

Questo repo è **privato** perché contiene l'identità dell'app Molly&Cody
(`and.mollycody.app01`) e la ricostruzione della sua API cloud. Due parti:

- **Integrazione Home Assistant** basata sull'**account Molly&Cody**
  (`custom_components/mollycody_feeder/`): porta in HA eroga, porzioni,
  programmazione dei pasti e l'ultimo pasto, usando le stesse credenziali
  dell'app originale. Le chiavi dell'app sono **incluse** in
  `app_keys.json` — qui è lecito perché il repo è privato.
- **Ricerca / reverse engineering** (`frida/`, `mc_client.py`,
  `tools/extract_keys/`, [`RESEARCH.md`](RESEARCH.md)): come è stato ricavato
  il protocollo e come riestrarre le chiavi se un aggiornamento dell'app le cambia.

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

> **Beta.** Il comando *Eroga* scrive il datapoint 201; va confermato con una prova reale sul feeder.

## Installazione (il repo è privato: niente Marketplace pubblico)

Serve HA **2025.6+**. Copia la cartella dell'integrazione in Home Assistant.

**Con Samba:** scarica il repo (**Code → Download ZIP**, o `git clone`), poi copia
`custom_components/mollycody_feeder` in `\\homeassistant.local\config\custom_components\`
(crea `custom_components` se non c'è). Riavvia Home Assistant.

**Con Terminal & SSH** (serve un token GitHub perché il repo è privato):

```bash
cd /config && mkdir -p custom_components && \
  git clone https://github.com/marcopiccinni/mollycody-research /tmp/mc && \
  rm -rf custom_components/mollycody_feeder && \
  cp -r /tmp/mc/custom_components/mollycody_feeder custom_components/ && rm -rf /tmp/mc
```

Poi riavvia Home Assistant.

## Configurazione

**Impostazioni → Dispositivi e servizi → + Aggiungi integrazione → Molly&Cody Smart Feeder.**
Scegli **App Molly&Cody**, poi:

1. **E-mail** e **password** del tuo account Molly&Cody (lo stesso dell'app sul telefono).
2. **Prefisso internazionale**: Italia `39`. **Regione**: `Europa`.
3. Scegli il **feeder** dall'elenco. Il campo IP è facoltativo: vuoto = ricerca automatica in rete locale.

La password **non viene salvata**: si conserva solo la sua impronta, per rinnovare la sessione quando scade. La local key del feeder viene recuperata da sola. Puoi tenere l'app sul telefono collegata **insieme** a Home Assistant.

## Entità

| Entità | Cosa fa |
|---|---|
| **Eroga** (pulsante) | fa uscire il cibo, nella quantità di *Porzioni* |
| **Porzioni** (numero) | porzioni usate dal pulsante *Eroga* (1–10) |
| **Programmazione pasti** (sensore) | pasti attivi; negli attributi orari, giorni e porzioni |
| **Pasto erogato** (evento) | a ogni erogazione (programmata / tasto / HA) |
| **Porzioni ultimo pasto**, **Origine ultimo pasto**, **Ultima erogazione** | dettagli dell'ultimo pasto |
| **Prossimo pasto programmato**, **Porzioni prossimo pasto** | prossimo pasto previsto dalla programmazione (orario e porzioni) |
| **Cibo erogato oggi** | porzioni erogate oggi, contando **tutti** i pasti: programmati, da tasto, da HA, da app |
| **Cibo previsto oggi** | porzioni che la programmazione prevede per l'intera giornata (attributi: erogate e rimanenti) |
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

Il feeder eroga **da solo** agli orari della sua programmazione interna, anche a HA spento. La gestisci dall'app Molly&Cody oppure da HA con **`mollycody_feeder.set_meal_plan`**, che **sostituisce** l'intera programmazione:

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

> Usa **un solo** metodo: o le automazioni di HA, o la programmazione interna del feeder (app o `set_meal_plan`). Gli stessi orari in due posti fanno uscire il cibo due volte.

## Telecamera

Non ancora disponibile da questa integrazione: il video del feeder usa un protocollo P2P da ricostruire dal dispositivo reale (prossimo passo). Fino ad allora guarda la telecamera nell'app Molly&Cody, mentre erogazione e pasti sono in HA.

## Chiavi dell'app

L'identità dell'app (uguale per tutti gli utenti) è in
`custom_components/mollycody_feeder/app_keys.json`. Se un aggiornamento dell'app la
cambia e l'accesso smette di funzionare, rigenerala con
[`tools/extract_keys`](tools/extract_keys/README.md) (richiede emulatore + Frida; vedi
[`RESEARCH.md`](RESEARCH.md)). Queste chiavi **non** vanno nel repo pubblico.

## Privacy

- La password non viene salvata: solo la sua impronta.
- La diagnostica oscura local key, sessione ed e-mail.
- `secrets.env`, `session.json` e `captures/` restano fuori da git.

## Test

```bash
python -m pytest        # 13 test (protocollo, config flow, erogazione, pasti)
```

## Note

Non affiliato a Molly&Cody né a Tuya. Usa l'API dell'app in modo non ufficiale: può cambiare con gli aggiornamenti. Licenza MIT.
