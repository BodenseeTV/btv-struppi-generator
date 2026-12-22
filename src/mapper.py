import math
from datetime import datetime, timedelta
from io import BytesIO
from math import isnan
from zoneinfo import ZoneInfo

import pandas as pd
from xsdata.formats.dataclass.serializers import XmlSerializer
from xsdata.formats.dataclass.serializers.config import SerializerConfig
from xsdata.models.datatype import XmlDateTime

from generated import SendungComplexType, TerminComplexType, TermintypSimpleType, TitelComplexType, InfosComplexType, \
    KlassifizierungComplexType, FormatgruppeSimpleType, AblauftypSimpleType, AblaufComplexType, LinkComplexType, \
    SenderComplexType, Programmdaten, AliasComplexType, TitelartSimpleType, MitwirkungComplexType, \
    MitwirkenderComplexType, MitwirkendertypComplexType, MitwirkendeFunktionSimpleType, \
    GruppeComplexType, FolgenangabenComplexType, TextComplexType, \
    TextartSimpleType, EpisodeComplexType, ExterneIdComplexType


TZ = ZoneInfo("Europe/Zurich")

def truncate(text: str, max_len: int = 36, suffix: str = "...") -> str:
    if len(text) <= max_len:
        return text
    return text[: max(0, max_len - len(suffix))] + suffix

def map_excel_to_xml(excel: BytesIO, start_date: datetime, end_date: datetime):
    df = pd.read_excel(excel,
                       header=1,
                       sheet_name=str(start_date.year),
                       converters={
                           "Kategorie": str,
                       })

    if start_date.year != end_date.year:
        new_year_df = pd.read_excel(excel,
                                    header=1,
                                    sheet_name=str(end_date.year),
                                    converters={
                                        "Kategorie": str,
                                    })
        df = pd.concat([df, new_year_df])

    df = df.rename(columns={"Datum\n": "Datum"})
    df["Datum"] = pd.to_datetime(df["Datum"])
    df["Datum"] = df["Datum"].dt.tz_localize(TZ).dt.floor(freq="ms") + timedelta(hours=5, minutes=0)
    df["Datum"] = df["Datum"].ffill()

    maske = df["Kategorie"] == "10 - Sendung"
    df["sendung_nr_im_jahr"] = pd.NA
    df.loc[maske, "sendung_nr_im_jahr"] = (
            df.loc[maske]
            .groupby(df.loc[maske, "Datum"].dt.year)
            .cumcount() + 1
    )

    df = df[df["Datum"] >= start_date]
    df = df[df["Datum"] <= end_date]

    m = df["Länge"].str.extract(r"(\d+):(\d+):(\d+):(\d+)").astype(float)
    df["Länge"] = (
            pd.to_timedelta(m[0], unit="h")
            + pd.to_timedelta(m[1], unit="m")
            + pd.to_timedelta(m[2], unit="s")
            + pd.to_timedelta(m[3] * 40, unit="ms")
    )

    df = df[df["Kategorie"].notna() & (df["Kategorie"].str.strip() != "")]
    df = df[df["Kategorie"].str.startswith("10")]

    struppi_sendungen: list[SendungComplexType] = []

    grouped_by = list(df.groupby("Datum"))
    enumerated = enumerate(grouped_by)

    for day_idx, (day_date, day_df) in enumerated:
        day_df["sendung_cumcount"] = (day_df["Kategorie"] == "10 - Sendung").shift(fill_value=False).cumsum()

        repeats_start: datetime = day_date

        if day_idx + 1 >= len(grouped_by):
            continue
        next_day = grouped_by[day_idx + 1]
        next_day_date = next_day[0]
        repeats_duration = next_day_date - day_date
        repeats_end = repeats_start + repeats_duration
        if end_date <= repeats_end:
            repeats_end = end_date

        print(f"{repeats_start} - {repeats_end} [{repeats_duration}]")

        additionals_df = day_df[day_df["Kategorie"] != "10 - Sendung"]
        additionals_duration = additionals_df["Länge"].sum(skipna=True)

        sendungen_df = day_df[day_df["Kategorie"] == "10 - Sendung"]
        sendungen_df["dauer"] = sendungen_df["Länge"].fillna(timedelta(hours=1))
        maske = sendungen_df["Länge"].notna()
        sendungen_df.loc[maske, "dauer"] += additionals_duration

        for _, sendung_s in sendungen_df.iterrows():
            print(
                f"- {sendung_s['Datum'].year}-{sendung_s['sendung_nr_im_jahr']} {sendung_s['Thema']} [{sendung_s['dauer']}]")

        repeation_duration = sendungen_df["dauer"].sum()
        repeats_count = math.ceil(repeats_duration / repeation_duration)

        print(f"{repeats_count}x {repeation_duration}")

        sendung_start = repeats_start
        for i in range(0, repeats_count):
            for _, sendung_s in sendungen_df.iterrows():
                if sendung_start >= repeats_end:
                    continue

                sendung_end = sendung_start + sendung_s["dauer"]
                if sendung_end > repeats_end:
                    sendung_end = repeats_end

                sendung_id = len(struppi_sendungen) + 1
                sendung = SendungComplexType(
                    sendung_id=str(sendung_id),
                    termin=TerminComplexType(
                        termin_id=str(sendung_id),
                        reihenfolge=sendung_id,
                        termintyp=TermintypSimpleType.NEU,
                        start=XmlDateTime.from_datetime(sendung_start),
                        ende=XmlDateTime.from_datetime(sendung_end)
                    ),
                    titel=TitelComplexType(
                        termintitel=sendung_s["Thema"],
                        alias=[
                            AliasComplexType(
                                titelart=TitelartSimpleType.TITEL,
                                aliastitel=truncate(sendung_s["Thema"], 36, "..."),
                            ),
                            AliasComplexType(
                                titelart=TitelartSimpleType.ORIGINALTITEL,
                                aliastitel=sendung_s["Thema"],
                            ),
                        ],
                        episoden=[
                            EpisodeComplexType(
                                episodentitel=sendung_s["Thema"],
                                episodenreihenfolge=sendung_s["sendung_nr_im_jahr"]
                            )
                        ]
                    ),
                    text=[
                        TextComplexType(
                            textart=TextartSimpleType.BESCHREIBUNG,
                            value=sendung_s["Synopsis\nmax. 150 Zeichen inkl. Leerzeichen"]
                        )
                    ],
                    infos=InfosComplexType(
                        klassifizierung=KlassifizierungComplexType(
                            formatgruppe=FormatgruppeSimpleType.SONSTIGES
                        ),
                        folge=FolgenangabenComplexType(
                            # serien_id="LFS",
                            staffel=sendung_s["Datum"].year,
                            folgennummer=sendung_s["sendung_nr_im_jahr"]
                        )
                    ),
                    mitwirkende=MitwirkungComplexType(
                        mitwirkender=[
                            MitwirkenderComplexType(
                                funktion=MitwirkendeFunktionSimpleType.PRODUKTIONSFIRMA,
                                reihenfolge=1,
                                mitwirkendentyp=MitwirkendertypComplexType(
                                    gruppe=GruppeComplexType(
                                        name="Lokalfernsehen Steckborn",
                                        aliasname=["LFS"],
                                    )
                                )
                            )
                        ]
                    )
                )

                if not isnan(sendung_s["ANr"]):
                    sendung.externe_id = [
                        ExterneIdComplexType(
                            externe_id=str(int(sendung_s["ANr"])),
                            quelle="LFS-Archivnummer"
                        )
                    ]

                struppi_sendungen.append(sendung)

                sendung_start = sendung_end
        print()

    programm_daten = Programmdaten(
        generierungsdatum=XmlDateTime.from_datetime(pd.to_datetime(datetime.now(TZ)).floor(freq="ms")),
        sender=[
            SenderComplexType(
                sendername="BodenseeTV",
                senderkuerzel="BTV",
                vps=False,
                kontaktdaten="redaktion.steckborn@bodenseetv.ch",
                senderlogo=[
                    LinkComplexType(
                        link="https://struppi.bodenseetv.ch/images/logo.jpg"
                    )
                ],
                ablauf=[
                    AblaufComplexType(
                        ablauftyp=AblauftypSimpleType.ABLAUF,
                        ablaufstart=XmlDateTime.from_datetime(start_date),
                        ablaufende=XmlDateTime.from_datetime(end_date),
                        sendung=struppi_sendungen
                    )
                ]
            )
        ]
    )

    config = SerializerConfig(
        pretty_print=True,
        xml_declaration=False
    )
    serializer = XmlSerializer(config=config)
    return serializer.render(programm_daten, {
        None: "http://struppi.tv/xsd/",
        "xsd": "http://www.w3.org/2001/XMLSchema",
        "xsi": "http://www.w3.org/2001/XMLSchema-instance"
    })
