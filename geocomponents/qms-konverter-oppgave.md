# Konverter QMS og domenedokument til datasettbeskrivelse

Lag en konverter som leser QMS-JSON og et domenedokument i YAML og skriver en validert datasettbeskrivelse i YAML.

Konverteren tilrettelegges slik at tilføjelser i domeneregler enkelt kan tas inn og UML-inndataformatet senere kan byttes uten å påvirke resten av koden.

## 1. Les og valider domenedokumentet

Definer Pydantic-modeller for domenedokumentet i `src/geocomponents/descriptions/models.py`. `general` krever `srid` som heltall og `has_z` som boolsk verdi. Både `general` og navngitte samlinger under `collections` kan angi `outward_identifier` og `server_managed`. Avvis ukjente nøkler, ugyldige samlingsnavn og stisegmenter, samt samlingsnøkler som bare skiller seg i store og små bokstaver.

En samling kan ikke angi egen `outward_identifier` når den finnes i `general`. En samling kan legge til egne `server_managed`-stier, men ikke gjenta en sti fra `general`. Test disse reglene uten å lese QMS. Sjekk ikke om stiene finnes i en objekttype på dette trinnet.

## 2. Les QMS

Les `FeatureTypes`, også nøstede `AttributeTypes`, geometri og kodelister fra `DefaultAttributeTypes`. Bevar lovlig skrivemåte fra UML, inkludert camelCase og `æøå`. Ikke translitterer, gjør navn til små bokstaver eller hopp over attributter med ukjent type. Avvis QMS-typer som ikke kan oversettes, og avvis motstridende kodelister med samme navn. QMS-strukturen er maskingenerert; det trengs ikke egne typekontroller for hvert JSON-ledd.

Bruk `Objektkatalog.Kortnavn` som datasettets `name` og `ObjektkatalogFullstendigNavn` som `title`. Bruk eventuell `Versjon` i beskrivelsen. La valideringen av datasettbeskrivelsen avvise et ulovlig `Kortnavn`; ikke lag et erstatningsnavn. La parseren produsere en inndatakilde-uavhengig mellomform som neste trinn kan bruke også med andre UML-formater.

## 3. Sett sammen og valider datasettbeskrivelsen

Bruk `general` på alle samlinger og samlingsspesifikke innstillinger bare på samlingen de navngir. Avvis domenereferanser til ukjente samlinger. Valider den sammensatte beskrivelsen med `DatasetDef.model_validate()` og `resolve_dataset()` før YAML skrives. Da må stier fra `general` finnes med eksakt skrivemåte i **hver** samling, mens samlingsspesifikke stier må finnes i sin samling. Gjenbruk denne stivalideringen fremfor å lage en egen stioppslag-funksjon i konverteren.

Gi kommandolinjen påkrevde argumenter for QMS-fil, domenefil og utfil. Datasettets navn kommer fra QMS, ikke fra et kommandolinjeargument. Skriv utfilen først når hele beskrivelsen er validert.

## Akseptansekriterier

- Hvert trinn har egne tester. En ende-til-ende-test konverterer FKB-Bane 5.0 og laster resultatet som en datasettbeskrivelse. Resultatet har `name: FKBBane`, `title: FKB-Bane`, samlingene `Jernbaneplattformkant` og `Spormidt` samt UML-stien `identifikasjon.lokalId`.
- Tester dekker ugyldige navn og navnekollisjoner, ukjente QMS-typer, ugyldig domenestruktur, konflikter mellom `general` og samlingsinnstillinger, ukjente samlinger og stier som ikke finnes i én av samlingene.
- Lovlige UML-navn beholdes uendret i YAML. En ugyldig eller ufullstendig beskrivelse fører til feil uten at utfilen opprettes.
