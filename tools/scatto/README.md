# Scatto

Scatto misura quanto le risposte delle intelligenze artificiali conoscono e citano un negozio online quando un utente italiano chiede consiglio per un acquisto. Parte dal solo indirizzo del negozio e usa l'istanza Scipio per fare le domande e giudicare le menzioni.

```
scatto https://www.esempio.it/               resoconto leggibile
scatto --json https://www.esempio.it/        risultato JSON
scatto --finto https://www.esempio.it/       risultato finto, nessuna domanda fatta
scatto --da-cartella DIR URL                 ricalcola da dati già raccolti, senza nuove domande
```

La configurazione (chiavi, cartella dati, limiti di spesa) sta in un `.env` accanto allo script, fuori dal controllo di versione.

## Il giro

1. Scipio (`POST /tools/analyze`) legge il sito: nome, alias, concorrenti, categorie.
2. Dieci domande: tre sul negozio, che lo nominano, e sette generiche d'acquisto, scritte da DeepSeek in italiano senza nomi di negozi.
3. Scipio (`POST /reports`) pone ogni domanda una volta a ChatGPT, Gemini, Google AI Mode e Google AI Overview tramite Cloro. Jev di TypeSafe giudica quali marchi sono menzionati.
4. DeepSeek classifica i concorrenti (negozio, marketplace, produttore, altro) e giudica le risposte alle domande sul negozio.
5. Scatto calcola il punteggio e DeepSeek scrive la scheda dai soli numeri. Le righe finali della scheda (metodo, giudici, configurazione, copertura, impronta) le scrive il programma.

## Il punteggio da 0 a 100

Sulle sole risposte valide:

- presenza = risposte che citano il negozio / risposte valide
- copertura = domande con almeno una citazione / domande con almeno una risposta valida
- quota = citazioni del negozio / (citazioni del negozio + citazioni dei concorrenti), contando solo i concorrenti classificati come negozi e ogni marchio al massimo una volta per risposta
- generico = 0,50 × presenza + 0,25 × copertura + 0,25 × quota
- conoscenza = media dei punti sulle domande sul negozio: conosce 1, vago 0,5, non conosce 0, confonde 0
- punteggio = 100 × (0,7 × generico + 0,3 × conoscenza), con 0,3 = domande sul negozio / domande totali

Se una delle due parti non ha risposte valide, il punteggio è l'altra parte sola. Fasce: da 60 ottimo, da 35 buono, da 15 sufficiente, sotto scarso; assente se il negozio non è mai citato né conosciuto. Sotto l'80% di risposte valide (AI Overview non mostrato escluso) l'analisi fallisce e non produce punteggio.

Il calcolo è la funzione `ranking` in `scatto.py`.

## Dati conservati e impronta

Ogni analisi salva in una cartella propria le risposte complete e i giudizi. `impronte.sha256` contiene lo SHA-256 di ogni file raccolto, nel formato di `sha256sum -c`. L'impronta di quell'elenco finisce nei dati e nella scheda: chi ha i file può verificare che non sono cambiati dopo la pubblicazione.

## Registro delle versioni

Punteggi di versioni con formula diversa non vanno confrontati fra loro.

- **scatto-0.9.1**: la scheda riporta versioni dei giudici, configurazione, copertura per servizio (risposte AI, nessuna risposta AI, raccolta fallita) e impronta SHA-256 dei dati. Formula invariata rispetto a 0.9.
- **scatto-0.9**: marketplace e produttori esclusi dai concorrenti; contano solo i negozi.
- **scatto-0.8**: nuovi tentativi quando DeepSeek risponde con JSON malformato. Formula invariata.
- **scatto-0.7**: il giudice di conoscenza considera vago chi elenca alternative senza fatti specifici sul negozio.
- **0.6**: domande sul negozio più difficili (opinioni, alternative, confronto con un concorrente); conosce solo con fatti che non vengono dal sito del negozio.
- **0.5**: dieci domande, tre sul negozio con il giudizio di conoscenza (peso 0,3).
- **0.4**: fonti contate come nella regola di Scipio per Cloro (solo le fonti della risposta).
- **0.3**: domande generiche riscritte in italiano.
- **0.2**: prima formula, solo domande generiche.

## Limiti noti

- **Misura singola.** Ogni domanda è posta una volta per servizio: le IA rispondono in modo diverso a ogni richiesta, quindi il valore è indicativo e non c'è un intervallo di confidenza. Differenze di pochi punti fra due negozi non sono significative.
- **Domande diverse a ogni analisi.** Le domande generiche vengono riscritte ogni volta; due analisi dello stesso negozio possono differire anche di molti punti.
- **Negozi che sono anche marchi.** Se il negozio vende soprattutto prodotti propri, i concorrenti trovati sono spesso produttori, esclusi dai conti: la quota sale al massimo e il punteggio risulta più alto.
- **Giudici automatici.** Menzioni (Jev) e conoscenza (DeepSeek) sono giudizi di modelli e possono sbagliare; una persona li rivede a campione.
- **AI Overview.** Google spesso non mostra l'AI Overview; quelle domande non contano come errori ma riducono le risposte su cui si calcola.
- **Raccolta.** Le risposte arrivano dalle interfacce pubbliche tramite un fornitore terzo; una parte può mancare (riportata come raccolta fallita).
