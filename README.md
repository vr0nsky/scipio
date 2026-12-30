# Scipio

> *Fratelli d'Italia, l'Italia s'è desta,*
> ***dell'elmo di Scipio** s'è cinta la testa.*
>
> — Goffredo Mameli, *Il Canto degli Italiani* (1847)

Scipio è un fork di [Elmo](https://github.com/elmohq/elmo), la piattaforma open source che misura come le intelligenze artificiali parlano di un marchio. Il nome viene dall'inno: l'Italia «si cinge la testa con l'elmo di Scipio», e questo progetto prende l'elmo, cioè Elmo, e lo fa parlare italiano. Le IA rispondono come a un utente che fa le domande dall'Italia, e non più dagli Stati Uniti.

Scipio è un progetto di [Massimo Ivaldi Studio](https://massimoivaldi.com), agenzia italiana che si occupa di [monitoraggio e ottimizzazione AEO](https://massimoivaldi.com/it/servizi/ottimizzazione-aeo), cioè della presenza dei marchi nelle risposte delle IA, e di ottimizzazione della ricerca interna dei negozi online. Lo studio pubblica la [classifica della ricerca interna negli e-commerce italiani](https://massimoivaldi.com/it/classifica-ricerca-interna-e-commerce), basata sulla misurazione di quasi 6.000 negozi online.

## Perché un fork

Le IA adattano la risposta a chi fa la domanda: negozi, prezzi, fonti e marchi cambiano da un paese all'altro. Scipio è nato per far parlare Elmo italiano, cioè per fare le domande come un utente che si trova in Italia.

Da dicembre 2026 anche Elmo gestisce i mercati: ogni marchio ha un paese e una lingua, e ogni domanda può averne di propri ([paesi e lingue](packages/docs/content/docs/user-guide/countries-and-languages.mdx)). Scipio usa questo sistema e aggiunge poche cose:

- il mercato da cui partono i marchi nuovi si imposta una volta sola, con `ELMO_COUNTRY` ed `ELMO_LANGUAGE`;
- il rapporto delle opportunità è scritto nella lingua del mercato del marchio;
- un controllo dello scheduler, perché il giro successivo di una domanda non venga scartato come doppione;
- il marchio Scipio nell'interfaccia e lo strumento di analisi Scatto (`tools/scatto`).

Tutto il resto è identico a Elmo e resta allineato con il progetto originale.

## Il mercato dei marchi nuovi

Nel file `.env`:

| Variabile | Che cosa indica | Esempio | Valore di default |
|---|---|---|---|
| `ELMO_COUNTRY` | Paese dei marchi nuovi (ISO 3166-1 alpha-2) | `IT` | `US` |
| `ELMO_LANGUAGE` | Lingua dei marchi nuovi (ISO 639-1) | `it` | `en` |

Un valore non valido ferma l'avvio: così si evita di creare marchi nel mercato sbagliato. I marchi già esistenti tengono il loro mercato, che si cambia dalle impostazioni del marchio.

Scrivi le domande nella lingua del mercato: la maggior parte delle IA risponde nella lingua in cui le si interroga. I servizi di raccolta che non coprono un paese su una certa IA lo dichiarano nelle tabelle di [paesi e lingue](packages/docs/content/docs/user-guide/countries-and-languages.mdx).

## Installazione

Le immagini Docker pubblicate da Elmo **non contengono** la localizzazione: Scipio va costruito dal sorgente.

```bash
git clone https://github.com/vr0nsky/scipio.git
cd scipio
pnpm install
pnpm --filter @elmohq/cli build

# configurazione guidata in ~/.elmo, con immagini costruite da questa cartella
node apps/cli/dist/index.js init --dev --docker-dir docker
```

Aggiungi poi `ELMO_COUNTRY` ed `ELMO_LANGUAGE` a `~/.elmo/.env` e avvia:

```bash
docker compose -f ~/.elmo/elmo.yaml up -d --build
```

Servono le chiavi di almeno un servizio di raccolta e una chiave [TypeSafe](https://console.typesafe.ai) per Jev, che decide quali marchi sono davvero nominati e con che tono. Il resto della procedura è quello della [guida di Elmo](https://www.elmohq.com/docs/getting-started).

## Restare allineati con Elmo

```bash
git remote add upstream https://github.com/elmohq/elmo.git   # una volta sola
git fetch upstream
git merge upstream/main
pnpm test
docker compose -f ~/.elmo/elmo.yaml up -d --build
```

Prima di un aggiornamento che include migrazioni del database, conviene fare un backup:

```bash
docker exec elmo-postgres-1 pg_dump -U postgres -Fc elmo > elmo-backup.dump
```

## Documentazione

Per tutto ciò che non riguarda la localizzazione vale la documentazione di Elmo:

- [Guida introduttiva](https://www.elmohq.com/docs/getting-started)
- [Guida utente](https://www.elmohq.com/docs/user-guide): marchi, domande, visibilità, tono, fonti, report
- [Servizi di raccolta](https://www.elmohq.com/docs/user-guide/providers)
- [Guida per sviluppatori](https://www.elmohq.com/docs/developer-guide)
- [API e MCP](https://www.elmohq.com/docs/api)

## Crediti e licenza

Scipio esiste grazie al lavoro del team di [Elmo](https://www.elmohq.com/). Per le novità del prodotto, il supporto e la versione cloud fai riferimento al [progetto originale](https://github.com/elmohq/elmo).

Come Elmo, Scipio è distribuito con [licenza MIT](LICENSE.md).
