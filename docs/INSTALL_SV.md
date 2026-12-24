# Installation och migration till 0.2

HEMS Client samlar in valda Home Assistant-mätvärden, skickar dem till HEMS och
visar HEMS beslut som entiteter. Den styr inte växelriktare, laddare eller andra
laster. Din egen automation eller template utför den lokala styrningen.

## Installera

1. Lägg till `https://github.com/friskens/ha-hems` som anpassat
   integrationsrepo i HACS och visa förhandsversioner.
2. Installera en publicerad HEMS Client-release och starta om Home Assistant.
3. Lägg till **HEMS Client** under Inställningar → Enheter och tjänster.
4. Ange HEMS HTTPS-basadress eller fullständig endpoint och API-nyckel. En
   basadress får automatiskt `/battery`; en uttrycklig sökväg behålls.
5. Välj de befintliga sensorer som klienten frågar efter. Fixa eventuella
   Repairs för saknad eller inkompatibel sensor.
6. Bygg en lokal automation som triggar när `sensor.hems_decision` ändras.
   Lägg till villkor för färskt beslut, en `choose`-gren per action och
   `mode: restart` så att ett nytt beslut avbryter en tidigare sekvens.

## Viktigt vid uppgradering från 0.1

> **Brytande ändring:** 0.2.0a1 kör inga adapter-skript och gör inga HA-serviceanrop
> för att styra utrustning. Bygg och testa din automation innan uppgraderingen
> om du tidigare använde HEMS Clients adapterstyrning.

Beslutssensorn visar fortfarande bland annat `action`, `power_kw`, `power_w`,
`command_interval_seconds`, `loads` och om beslutet är färskt. För
`selfconsumption` betyder `power_kw` maximalt tillåten urladdning; noll blockerar
urladdning. Betydelsen för varje action finns i [PROTOCOL.md](PROTOCOL.md).

Laster och billaddare är endast information. Matcha en laddare på dess stabila
HEMS-`uid`, eller en annan last på `id`. Ett namn från HEMS är endast ett
visningsnamn och kan ändras utan att entiteten byts. En tillfälligt frånvarande
utgång raderas inte automatiskt.

## Mätvärden och färskhet

Nätimport är positiv och batteriladdning positiv. Välj icke-överlappande
solproduktionssensorer och inkludera PV som laddar batteriet direkt. Tre
fasströmmar måste väljas tillsammans från nätmätaren vid anslutningspunkten,
inte växelriktarens egna fasströmmar.

Ett långsamt källsystem stoppar inte utbytet direkt. Klienten skickar senast
giltiga värde och markerar fältet som `stale` efter kontraktets tidsgräns.
Saknade värden uppfinns aldrig som noll. Ett Repair gäller felaktigt eller
saknat sensorval, inte en vanlig tillfällig försening.

## Bilens kabel

När HEMS har en laddbox visar inställningarna ett steg efter mätkällorna där du
kan välja en binär sensor som är på när en bil är inkopplad. Öppna
inställningarna när integrationen har fått sitt första svar från HEMS, eftersom
laddboxarna och lasterna hämtas därifrån.

Välj laddboxens sensor, inte bilens. Bilen kan vara inkopplad någon annanstans.

Har laddboxen bara en status i text gör du en egen sensor av den i
`configuration.yaml`. Finns raden `template:` redan där lägger du till resten
under den:

```yaml
template:
  - binary_sensor:
      - name: Bil inkopplad
        unique_id: bil_inkopplad
        device_class: plug
        state: "{{ states('sensor.laddbox_status') not in ['disconnected'] }}"
        availability: "{{ states('sensor.laddbox_status') not in ['unavailable', 'unknown', 'offline'] }}"
```

1. Byt `sensor.laddbox_status` mot sensorn för din laddbox på båda raderna.
2. På raden `state` skriver du alla lägen som betyder att ingen bil är inkopplad.
3. På raden `availability` skriver du alla lägen som betyder att laddboxen
   saknar kontakt.
4. Starta om Home Assistant och välj sedan den nya sensorn i HEMS Client.

Raden `availability` behövs. Utan den räknas bilen som inkopplad när laddboxen
tappar kontakten.

## Laster

För varje last i HEMS finns ett steg med två valfria sensorer:

- **Effekt:** lastens egen effekt. HEMS använder den när "HEMS kan läsa lastens
  förbrukning" är på för lasten.
- **Givare för gränserna:** en sensor med ett tal, till exempel varmvattnets
  temperatur. När HEMS har fått ett värde ställer du in lägsta och högsta gräns
  för lasten i HEMS.

HEMS Client läser bara sensorerna. Din automation slår på och av lasten.

## Flera laddboxar

När HEMS listar mer än en laddbox visar inställningarna ett steg per laddbox
efter mätkällorna. Där väljer du tre valfria sensorer: laddboxens effekt, bilens
laddnivå och om en bil är inkopplad.

Valen sparas på laddboxens `uid` och följer med om den byter namn. Väljer du
ingen sensor för alla laddboxars effekt skickas summan, och då behöver varje
laddbox en effektsensor. Har du bytt ut eller tagit bort en laddbox visas den i
ett eget steg, där du kan ta bort dess sensorer.

Använder flera bilar samma laddbox väljer du en sensor som följer den
inkopplade bilen, till exempel en template-sensor. Den ska vara `unknown` när
det inte går att veta vilken bil det är. Då skickas ingen nivå.

## Följsamhet

HEMS följsamhet är en mjuk informationssignal: följer, följer inte, väntar eller
kan inte avgöra. Den använder lokala mätningar efter ett nytt beslut men skriver
aldrig, försöker aldrig igen och skickas inte tillbaka till HEMS. När en action
är ny väntar den först; ett färskt HEMS-svar och en separat lokal observation
krävs innan den kan säga något säkert.

Se även [migration för lokal automation](LOCAL_AUTOMATION_MIGRATION.md) för
vad som försvinner från 0.1 och hur `loads` skiljer billaddning (`charge` /
`stop`) från flyttbara laster (`on` / `off`).
