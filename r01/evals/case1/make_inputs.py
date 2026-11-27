"""Build the original marsh-stage paper and its raster field plate with PyMuPDF."""

from pathlib import Path

import fitz


WIDTH, HEIGHT = 595, 842
LEFT, RIGHT = 47, 548
COLUMN, GAP = 239, 23
SECOND = LEFT + COLUMN + GAP
INK = (0.12, 0.16, 0.19)
ACCENT = (0.16, 0.31, 0.34)
RULE = (0.62, 0.69, 0.70)
PAPER = (0.91, 0.94, 0.94)
FONTS = {
    "body": fitz.Font("tiro"),
    "bold": fitz.Font("tibo"),
    "italic": fitz.Font("tiit"),
    "sans": fitz.Font("helv"),
}


def line(writer, x, y, value, size, face):
    font = FONTS[face]
    missing = sorted({char for char in value if not font.has_glyph(ord(char))})
    if missing:
        raise ValueError(f"Unsupported characters in {face}: {missing!r}")
    writer.append((x, y), value, font=font, fontsize=size)


def label(page, x, y, value, size=10, face="body", color=INK):
    writer = fitz.TextWriter(page.rect)
    line(writer, x, y, value, size, face)
    writer.write_text(page, color=color)


def paragraph(page, x, y, value, width=COLUMN, size=10.5, face="body", leading=13.5):
    writer = fitz.TextWriter(page.rect)
    font = FONTS[face]
    words = iter(value.split())
    current = next(words)
    for word in words:
        candidate = f"{current} {word}"
        if font.text_length(candidate, fontsize=size) <= width:
            current = candidate
        else:
            line(writer, x, y, current, size, face)
            y += leading
            current = word
    line(writer, x, y, current, size, face)
    writer.write_text(page, color=INK)
    return y + leading + 5


def paragraphs(page, x, y, texts):
    for value in texts:
        y = paragraph(page, x, y, value)
    return y


def heading(page, x, y, value, major=False):
    label(page, x, y, value, 13 if major else 11, "bold", ACCENT)
    return y + 19


def page_frame(doc, printed_page):
    page = doc.new_page(width=WIDTH, height=HEIGHT)
    label(page, LEFT, 31, "COASTAL OBSERVATION PAPERS", 8, "sans", ACCENT)
    label(page, 450, 31, "Vol. 8, No. 2  ·  2024", 8, "sans", ACCENT)
    page.draw_line((LEFT, 40), (RIGHT, 40), color=RULE, width=0.55)
    page.draw_line((LEFT, 795), (RIGHT, 795), color=RULE, width=0.55)
    label(page, LEFT, 812, "Marr et al.  ·  Marsh-creek stage records", 8, "sans", ACCENT)
    label(page, 537, 812, str(printed_page), 8, "sans", ACCENT)
    return page


def equation(page, x, y, runs, number):
    writer = fitz.TextWriter(page.rect)
    start = x
    for value, size, shift in runs:
        line(writer, x, y + shift, value, size, "body")
        x += FONTS["body"].text_length(value, fontsize=size)
    line(writer, start + COLUMN - 33, y, f"({number})", 10.5, "body")
    writer.write_text(page, color=INK)
    return y + 24


WINDOWS = (
    ("W01", "Spring", "150", "2.4", "1.1", "—"),
    ("W02", "Spring", "146", "2.2", "1.3", "—"),
    ("W03", "Spring", "152", "2.7", "1.5", "—"),
    ("W04", "Spring", "148", "2.5", "1.4", "—"),
    ("W05", "Spring", "141", "2.0", "1.2", "—"),
    ("W06", "Spring", "149", "2.8", "1.6", "a"),
    ("W07", "Neap", "144", "1.8", "1.1", "—"),
    ("W08", "Neap", "147", "2.1", "1.3", "—"),
    ("W09", "Neap", "142", "1.9", "1.2", "—"),
    ("W10", "Neap", "146", "2.2", "1.5", "—"),
    ("W11", "Neap", "151", "2.3", "1.6", "—"),
    ("W12", "Neap", "140", "1.7", "1.3", "—"),
)


def table_part(page, top, rows, continued=False):
    caption = "Table 1. Paired stage errors by tidal window."
    if continued:
        caption = "Table 1. Paired stage errors by tidal window (continued)."
    label(page, LEFT, top - 9, caption, 10, "bold", ACCENT)
    row_height = 16
    edges = (LEFT, 122, 219, 278, 364, 468, RIGHT)
    lower_header = top + row_height
    bottom = top + row_height * (2 + len(rows))
    page.draw_rect((LEFT, top, RIGHT, lower_header + row_height), color=None, fill=PAPER)
    for index in range(len(rows) + 3):
        y = top + index * row_height
        page.draw_line((LEFT, y), (RIGHT, y), color=RULE, width=0.55)
    for index, x in enumerate(edges):
        y = top if index in (0, 3, 5, 6) else lower_header
        page.draw_line((x, y), (x, bottom), color=RULE, width=0.55)
    for column, value in ((0, "Matched observations"), (3, "Mean absolute error (cm)"), (5, "Review")):
        label(page, edges[column] + 7, top + 11.5, value, 9, "bold")
    body = (("Window", "Tide class", "Pairs, n", "Raw", "Corrected", "Flag"), *rows)
    for index, cells in enumerate(body):
        for column, value in enumerate(cells):
            face = "bold" if index == 0 else "sans"
            label(page, edges[column] + 7, lower_header + index * row_height + 11.5, value, 9, face)
    if continued:
        return paragraph(
            page, LEFT, bottom + 14,
            "Note. a, a staff-gauge check within ten minutes of the crest. "
            "A dash indicates that a check was not made within that interval.",
            RIGHT - LEFT, 9, "italic", 11.5,
        )
    return bottom


def profile_figure(page, x, y):
    left, top = x + 27, y + 13
    right, bottom = x + COLUMN - 6, y + 85
    page.draw_line((left, top), (left, bottom), color=INK, width=0.7)
    page.draw_line((left, bottom), (right, bottom), color=INK, width=0.7)
    label(page, left, y + 4, "Stage (cm)", 8, "sans")
    for value in range(0, 81, 20):
        level = bottom - value * (bottom - top) / 80
        label(page, x + 7, level + 3, str(value), 7.5, "sans")
        page.draw_line((left - 3, level), (left, level), color=INK, width=0.6)
    for minute in range(0, 151, 30):
        tick = left + minute * (right - left) / 159
        label(page, tick - 5, bottom + 12, f"{minute / 60:g}", 7.5, "sans")
        page.draw_line((tick, bottom), (tick, bottom + 3), color=INK, width=0.6)
    label(page, left + 55, bottom + 24, "Hours from window start", 8, "sans")
    reference = (18, 27, 44, 60, 67, 63, 53, 39, 25, 13)
    raw = (21, 29, 47, 62, 71, 67, 55, 42, 28, 15)
    for values, color, dashes in ((raw, ACCENT, "[3 2] 0"), (reference, INK, None)):
        points = [
            (left + index * (right - left) / (len(values) - 1), bottom - value * (bottom - top) / 80)
            for index, value in enumerate(values)
        ]
        page.draw_polyline(points, color=color, width=1, dashes=dashes)
    return paragraph(
        page, x, bottom + 43,
        "Figure 1. Stage over tidal window W06. Solid line, vented reference. "
        "Dashed line, uncorrected pressure record. The ordering of the peaks "
        "can be inspected independently of the error summaries in Table 1.",
        size=9, face="italic", leading=11.5,
    )


def introduction(doc):
    page = page_frame(doc, 41)
    label(page, LEFT, 86, "A pressure correction for tidal-stage records", 23, "bold")
    label(page, LEFT, 112, "from shallow marsh creeks", 23, "bold")
    label(page, LEFT, 139, "Iona Marr¹†, Caleb Sen¹ and Tessa Vale²", 12, "body")
    label(page, LEFT, 157, "¹ Fenwick Coastal Field Station, Instrumentation Group", 10, "body")
    label(page, LEFT, 171, "² North Inlet Water Survey, Monitoring Unit", 10, "body")
    page.draw_line((LEFT, 183), (RIGHT, 183), color=RULE, width=0.55)
    label(page, LEFT, 201, "Abstract", 12, "bold", ACCENT)
    y = paragraph(
        page, LEFT, 218,
        "Low-cost pressure loggers can extend tidal-stage observations into marsh creeks "
        "but are sensitive to air pressure and differences in installation datum. We compared "
        "a fixed pressure correction with raw stage at a single shallow crossing. An "
        "atmospheric logger on the adjacent bank supplied the pressure record, and a vented "
        "logger at the crossing provided an independent reference. Across 12 spring and neap "
        "tidal windows, the median of the window-level mean absolute errors fell from 2.2 "
        "to 1.3 cm after correction. Peak timing was examined independently of stage error "
        "using the aligned records and available staff notes. The comparison describes performance over "
        "short windows at an installation with a fixed benchmark and a documented maintenance "
        "history. It supports retaining the atmospheric record with the stage archive.",
        RIGHT - LEFT, leading=13,
    )
    label(page, LEFT, y, "Keywords: pressure logger, marsh creek, water level, vertical datum", 9, "italic")
    page.draw_line((LEFT, y + 12), (RIGHT, y + 12), color=RULE, width=0.55)
    body_top = y + 39

    # The right column is painted first, as can happen in layout exports.
    right_end = paragraphs(page, SECOND, body_top, (
        "The paired deployment was intentionally modest. We placed a single pair of instruments at a crossing where the creek remained connected to the estuary through low water. Access from an open walkway allowed an observer to check the staff plate from the same side throughout the deployment. The post holding the recorders was separate from the timber supporting the walkway, which reduced the chance that a visitor changed the mounting depth. We chose this crossing to test a pressure correction before extending the method to sites without routine access.",
        "We asked whether the corrected record agreed more closely with the vented record than the raw stage did on the same time grid. Both comparisons used the same pairs rather than giving one record an advantage through a different completeness threshold. We also kept peak times out of the fitting step. A smaller amplitude error could occur without an improvement in timing, particularly when the top of a tide was broad or interrupted by a brief surface disturbance.",
        "To keep phase comparisons interpretable, we used one common clock for the two records. The start and end of each tidal window were defined from the reference logger, even when",
    ))
    y = heading(page, LEFT, body_top, "1 Introduction", major=True)
    left_end = paragraphs(page, LEFT, y, (
        "Creek gauges at low marsh crossings provide a record of high-water access and drainage on the ebb. A board-mounted staff plate can be read during site visits, but it cannot show how long water stood near a walkway overnight. Standard vented instruments are costly to rotate between crossings and their vent lines require regular inspection. Sealed pressure recorders are easier to move, and a single bank logger can sometimes provide air-pressure data for several nearby stations.",
        "The pressure of the overlying air and the height of the water column both contribute to the reading of a sealed sensor. Subtracting bank pressure converts the first part of the problem into one of matching clocks and units [1]. Installation depth creates another source of error. A different mounting height changes the baseline even if two pressure series vary together. Field crews can address the baseline with a visit to a benchmark, provided they record which plate, mark and time were used [2].",
        "We treated the vented instrument as a reference for agreement rather than an exact value for stage. Tilt, sediment accumulation and movement of a support can affect a pair of sensors at the same time. Our records were collected during the spring maintenance rotation so that installation details could be checked against the staff log.",
    ))
    assert max(left_end, right_end) < 757, "Page 1 text overlaps the correspondence note"
    page.draw_line((LEFT, 763), (LEFT + 109, 763), color=RULE, width=0.55)
    label(page, LEFT, 778, "† Correspondence: stage-study@fenwick.example.", 8.5, "body")


def methods(doc):
    page = page_frame(doc, 42)
    y = paragraph(
        page, LEFT, 67,
        "the sealed logger showed a wider crest. Each extracted window used a common set of "
        "160 nominal one-minute positions. Before pairing records, we retained the full "
        "installation time stamps so that agreement at matched times and disagreement at the "
        "edges of the record could be audited separately.",
    )
    y = heading(page, LEFT, y, "2 Materials and methods", major=True)
    y = heading(page, LEFT, y, "2.1 Crossing and instruments")
    y = paragraphs(page, LEFT, y, (
        "The crossing was 1.4 km upstream from the mouth of Fenwick Creek. We secured the sealed and vented recorders to adjacent holders on a steel post in a channel 5.6 m wide at the walkway. The sensing ports were below water at the lowest observational stage. A bank logger in a sheltered enclosure 18 m from the crossing recorded atmospheric pressure. An observer noted the time of each staff reading and whether the lower edge of the plate could be seen.",
        "The deployment covered 18 days in May. Each recorder sampled once per minute. We compared the clocks during installation and retrieval and rounded the aligned times to the nearest minute. A minute remained unpaired if a recorder had no usable reading after alignment. The common comparison retained pairs only when the sealed, bank and vented records were present. We did not interpolate missing minutes, including short gaps adjacent to a peak.",
    ))
    y = heading(page, LEFT, y, "2.2 Pressure conversion")
    y = paragraph(
        page, LEFT, y,
        "At time t, we converted sealed pressure p and bank air pressure to corrected stage. "
        "Density ρ was held at 1015 kg per cubic meter and g at 9.81 m per second squared. "
        "The datum adjustment α was set from the staff reading made during installation.",
    )
    y = equation(page, LEFT + 8, y, (
        ("η", 12, 0), ("t", 8, 3), (" = (p", 12, 0), ("t", 8, 3),
        (" − p", 12, 0), ("a,t", 8, 3), (") / (ρg) − α", 12, 0),
    ), 1)
    left_end = paragraph(
        page, LEFT, y,
        "The subscript a denotes air. Raw stage used the same datum convention and the "
        "sealed sensor's fixed commissioning pressure, without substitution of the bank record.",
    )

    y = heading(page, SECOND, 67, "2.3 Pairing and error summaries")
    y = paragraphs(page, SECOND, y, (
        "We selected six spring-tide and six neap-tide windows from the reference series before calculating errors. Each window fell around a single high-water crest. A field review excluded times when the sensor holder was under inspection and periods that extended outside the reference record. Spring windows were chosen from the three largest predicted tide days. Neap windows used the intervening series of smaller predicted ranges.",
        "We reported error in centimeters relative to the vented record. For each window and each version of stage, the signed sample error was the test reading minus the reference reading, both expressed in centimeters. When the window contained n usable pairs, we used the mean absolute error in Eq. (2). We then took a median across the 12 window values, giving each window the same weight.",
    ))
    y = equation(page, SECOND + 8, y, (
        ("MAE = n", 12, 0), ("−1", 8, -5), (" Σ |e", 12, 0),
        ("i", 8, 3), ("|", 12, 0),
    ), 2)
    right_end = paragraphs(page, SECOND, y, (
        "For timing, we identified the first minute at the maximum within each observed test series and its matched reference series. A timing difference is the test peak minute minus the reference peak minute. Broad crests could have consecutive equal readings after rounding. Using the first peak gave us a fixed rule for those cases, even though it made the comparison sensitive to a small change on a flat crest [3].",
        "The staff plate was used to check the alignment of instrument datum, and it was not substituted for any missing reference reading. We flagged a window when an observer recorded a staff reading within ten minutes of its crest. The flag describes an opportunity to check the installation under similar stage; it does not indicate that a second continuous series was available.",
    ))
    assert max(left_end, right_end) <= 630, ("Page 2 text overlaps Table 1", left_end, right_end)
    table_part(page, 641, WINDOWS[:6])


def results(doc):
    page = page_frame(doc, 43)
    y = table_part(page, 76, WINDOWS[6:], continued=True) + 23
    top = y
    y = heading(page, LEFT, y, "3 Results", major=True)
    y = heading(page, LEFT, y, "3.1 Stage agreement")
    y = paragraphs(page, LEFT, y, (
        "The comparison included 1,756 paired minutes. Window W03 provided the most usable pairs and W12 the fewest. The median window mean absolute error was 2.2 cm for raw stage and 1.3 cm for corrected stage. The correction reduced the mean absolute error in every listed window. W06 showed the largest raw error, while W12 showed the smallest. The largest corrected values were 1.6 cm, in W06 and W11.",
        "The separation between the two error columns tended to be wider during the spring windows. That pattern describes these windows, which sampled the higher water levels reached at the crossing. We did not balance atmospheric pressure trends between tide classes. A comparison of error by tide class would therefore also reflect differences among the days and conditions retained for the two sets of windows.",
        "Figure 1 shows the uncorrected and vented records for W06. It was the only window with a staff check near the crest, so its stage series could be inspected alongside a field reading. The figure reports the series on a common time axis and does not show the corrected series.",
    ))
    left_end = profile_figure(page, LEFT, y - 3)

    y = heading(page, SECOND, top, "3.2 Crest checks and coverage")
    right_end = paragraphs(page, SECOND, y, (
        "The recorded peaks did not always fall on the same minute. Across the 12 windows, the corrected peak was within three minutes of the reference peak in nine windows. Two windows had a broad shelf around high water, and choosing the first of several equal values moved their apparent crest earlier. The third window had a gap in paired readings on the rising limb. A gap does not move a reference timestamp, but it may alter which aligned minute qualifies as a test maximum.",
        "The check in W06 was made from the north end of the walkway, facing away from the inlet. The field observer used a removable sight card to reduce glare from the water. The staff log records that the reading was feasible, but it does not report repeated readings by a second observer. We therefore use the entry to corroborate the visit and the viewing conditions. We did not use it to estimate observer error.",
        "Some aligned minutes were removed during the clock check because an atmospheric reading repeated after a service visit. These removals reduced the number of reported pairs without changing the preselected endpoints of the windows. Reporting the number of pairs by window makes the error summaries easier to audit: the median across windows can be reproduced from the displayed errors, whereas a pooled minute-level error would require the underlying series.",
        "A season with more frequent inlet closures might lead to a different balance of flood and ebb conditions. The present windows are drawn from a maintained gauge, and the visit log describes only a short period when the crossing remained accessible. That coverage matters when considering whether the fixed correction can be used through an extended deployment.",
    ))
    assert max(left_end, right_end) < 778, ("Page 3 text exceeds body area", left_end, right_end)


def discussion(doc):
    page = page_frame(doc, 44)
    y = heading(page, LEFT, 67, "4 Discussion", major=True)
    y = heading(page, LEFT, y, "4.1 Implications for stage archives")
    left_end = paragraphs(page, LEFT, y, (
        "For the 12 windows studied here, the bank record improved agreement in stage after the datum was fixed at installation. This result is useful for deciding which files should accompany a short deployment. At a minimum, a reusable archive needs the atmospheric series, the clock check and the benchmark reading. Saving only the corrected series makes it difficult to revisit the pressure term if the bank logger is later found to have been disturbed.",
        "The phase check illustrates a different archival concern. A time chosen as a peak depends on how the largest values are handled after rounding and how missing observations are treated. Even a smooth series can contain more than one minute with the same maximum. We recommend recording the tie rule and the pairing limits alongside a stage error statistic so that a downstream user can separate clock issues from the behavior of a flat crest.",
        "A second visit to read the staff plate could reveal movement at the mounting post between installation and retrieval. At this crossing the permanent plate remained accessible during the visit, but other stations have no clear line of sight at high water. A separate measurement of the post elevation would protect the comparison in those settings, especially where inspection is organized around maintenance dates rather than a fixed tidal phase.",
        "We did not compare bank pressure sensors at different distances from the crossing. A logger moved farther inland might respond differently to a rapid change in weather. A single comparison at a sheltered crossing therefore leaves open the operational radius of the bank instrument. That issue becomes important if several creeks are monitored using one pressure series to reduce costs.",
        "The installation sketch retained with the visit log is reproduced on Plate S1. It records the relative placement of the walkway and the three instruments. The sketch was used to identify mounts at retrieval and was not used to infer spacing or sensor elevations.",
    ))

    y = heading(page, SECOND, 67, "4.2 Conditions for reuse")
    y = paragraphs(page, SECOND, y, (
        "The test did not assess sensor performance through winter or through changes in water density. The fixed conversion is most comparable to records collected over adjacent tide cycles with a stable mounting datum. At crossings affected by freshwater releases, a separate density record would help distinguish changes in water mass from a shift in stage. The same applies when periods of exposed sensor port occur within a planned observation window.",
        "An archive built from rotating instruments should also preserve explicit periods of removal. If a recorder is repositioned between two surveys, a comparison spanning that change needs a new reference to the staff plate. Combining two periods under one datum would make an apparent jump difficult to distinguish from a real change in water level.",
    ))
    y = heading(page, SECOND, y, "5 Conclusions", major=True)
    y = paragraph(
        page, SECOND, y,
        "Using contemporaneous bank pressure and an installation datum improved agreement with "
        "a vented recorder over spring and neap windows at the Fenwick crossing. The result "
        "concerns stage at paired minutes and leaves room for differences in crest timing. "
        "A longer comparison should repeat the benchmark check after maintenance and retain "
        "intervals with changing density as a separate analysis stratum.",
    )
    y = heading(page, SECOND, y, "Acknowledgments")
    y = paragraph(page, SECOND, y, "We thank the North Inlet maintenance crew for providing walkway access and the duty observers for preserving the original field log.")
    y = heading(page, SECOND, y + 4, "References", major=True)
    right_end = paragraphs(page, SECOND, y, (
        "[1] Bell, W. and Ivers, K. (2019). Clock alignment for compact water-level archives. Estuarine Field Methods 5, 17–28.",
        "[2] Fenn, L. (2020). Benchmark records for rotated creek gauges. North Inlet Water Survey, Field Bulletin 20-06.",
        "[3] Orla, E. and Kenning, M. (2022). Ties and plateaus in rounded coastal stage records. Coastal Observation Papers 6, 114–122.",
    ))
    assert max(left_end, right_end) < 778, ("Page 4 text exceeds body area", left_end, right_end)


def field_plate(doc):
    """Render the plate before embedding it so it has no searchable text layer."""
    with fitz.open() as original:
        sheet = original.new_page(width=WIDTH, height=HEIGHT)
        gray = (0.40, 0.40, 0.40)
        sheet.draw_rect((35, 35, 560, 804), color=None, fill=(0.97, 0.96, 0.94))
        label(sheet, 62, 89, "Plate S1. Field installation sketch", 17, "bold")
        label(sheet, 63, 112, "Fenwick Creek crossing   /   View from downstream", 10, "sans")
        sheet.draw_line((61, 128), (533, 128), color=gray, width=0.7)
        sheet.draw_rect((71, 161, 526, 638), color=gray, width=0.8)
        sheet.draw_polyline([(82, 450), (162, 453), (244, 536), (360, 538), (450, 457), (515, 450)], color=gray, width=1.5)
        sheet.draw_line((103, 329), (501, 329), color=INK, width=4)
        sheet.draw_line((158, 329), (158, 452), color=gray, width=1.4)
        sheet.draw_line((454, 329), (454, 456), color=gray, width=1.4)
        sheet.draw_line((193, 477), (424, 477), color=gray, dashes="[4 3] 0")
        sheet.draw_line((273, 431), (273, 535), color=gray, width=2.2)
        sheet.draw_rect((264, 484, 270, 514), color=INK, fill=gray)
        sheet.draw_rect((276, 483, 284, 514), color=INK)
        sheet.draw_rect((100, 422, 119, 437), color=INK, fill=gray)
        sheet.draw_line((110, 437), (110, 451), color=gray, width=1.3)
        label(sheet, 241, 316, "Walkway", 11, "sans")
        label(sheet, 87, 405, "Bank air logger", 10, "sans")
        label(sheet, 113, 584, "Sealed recorder", 10, "sans")
        label(sheet, 351, 584, "Vented reference", 10, "sans")
        sheet.draw_line((180, 578), (265, 502), color=gray, width=0.7)
        sheet.draw_line((347, 577), (283, 502), color=gray, width=0.7)
        label(sheet, 63, 670, "Station copy retained with the May visit log.", 10, "italic")
        label(sheet, 63, 688, "Sketch not to scale.", 10, "italic")
        label(sheet, 516, 782, "S1", 10, "sans")
        bitmap = sheet.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), colorspace=fitz.csGRAY, alpha=False)
    page = doc.new_page(width=WIDTH, height=HEIGHT)
    page.insert_image(page.rect, pixmap=bitmap, keep_proportion=False)


def main():
    target = Path(__file__).resolve().parent / "input" / "marsh-stage.pdf"
    with fitz.open() as doc:
        introduction(doc)
        methods(doc)
        results(doc)
        discussion(doc)
        field_plate(doc)
        doc.set_metadata({
            "title": "A pressure correction for tidal-stage records from shallow marsh creeks",
            "author": "Iona Marr, Caleb Sen and Tessa Vale",
            "subject": "Paired measurements at Fenwick Creek",
        })
        doc.save(target, garbage=4, deflate=True, no_new_id=True)


if __name__ == "__main__":
    main()
