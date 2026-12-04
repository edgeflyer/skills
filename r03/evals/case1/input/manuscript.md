# Testing a spectral gate for flow pulse detection in unseen river reaches

Elena Voss, Adrian Kelm and Nia Torres · Alder Basin Acoustic Observatory

## Abstract

**A01.** Passive recording can extend the spatial coverage of river monitoring, but a detector may learn the local acoustic background instead of the short-lived signal associated with a flow pulse. We evaluated a spectral gate using a holdout block design in which entire reaches were withheld from all tuning. The field material comprised 144 gauge-confirmed flow pulses from eight reaches, including 36 pulses in the four holdout blocks at two previously unseen reaches.

**A02.** On recorded holdout time with usable gauge data, the spectral gate yielded 0.29 false alarms per recorder-hour, compared with 0.37 for an energy threshold. The paired contrast was not significant. The detector may help prioritize clips for gauge inspection under conditions resembling those sampled here, but the field comparison does not establish that it can replace a gauge or recover the peak discharge of a pulse.

## 1. Monitoring problem

**I01.** Small rivers can respond to local rain faster than a field crew can reach a site. Pressure loggers provide a useful record at instrumented cross-sections, but field teams often want to know whether the same event was detectable farther downstream. An inexpensive recorder can leave an independent trace without requiring an instrument to remain in contact with the bed. The difficulty is that falling branches, traffic and short microphone vibrations may occupy the same band as a hydraulic event.

**I02.** Earlier field comparisons often withheld individual clips from a single installation [1]. This arrangement estimates the ability to recognize new sounds against a familiar background. Transfer to a different reach involves a different question, since an unfamiliar cross-section can have different standing waves and background levels even at comparable stage. We therefore compared detectors using final evaluation sites that contributed neither signal examples nor ambient recordings during calibration.

**I03.** Our aim was to test whether a compact detection rule retained enough information to support manual triage. Accordingly, the reference event was derived from the water-level record. A quiet interval entered the false alarm denominator only when the gauge could support its negative classification. The design did not treat the acoustic recording as an independent ground truth.

## 2. Field recordings and validation

**M01.** Eight gravel-bed reaches in the upper Alder basin were instrumented between late March and mid-May. At each reach, a weatherproof recorder was attached to a post above the ordinary high-water line, and a vented pressure logger was secured to the bed margin within 12 m of the post. The recorder was aimed across the channel to keep the upstream bank from dominating the field of view. Its height above water was recorded at each visit, but the height was not adjusted in response to individual events.

**M02.** Audio was sampled at 24 kHz. The pressure logger recorded stage at 1 Hz, and the two clocks were aligned at installation and retrieval using a tap audible in the recording and a manual time flag in the logger. Following the clock correction procedure in [2], we rejected intervals for which the residual offset exceeded 2 s. When a recorder continued after the logger stopped, the unmatched audio was retained in the archive but was excluded from both event matching and negative exposure.

**M03.** We defined a flow pulse as a gauge rise of at least 0.06 m within 90 s that was followed by a falling limb. A technician reviewed all threshold crossings without access to the acoustic labels. When two distinct rises occurred less than 40 s apart, only the first eligible rise contributed a reference onset. This rule prevented ringing immediately after a crest from entering the reference list as a second event. A detection was matched if its onset fell within 15 s of the reference onset, and each reference could be matched at most once.

**M04.** A block comprised one or more complete nights recorded under the same deployment at a single reach. Eight blocks from six reaches were released for calibration, and four blocks from two different reaches were kept for final evaluation. No reach contributed to both sets. The holdout blocks were opened only after the event-matching rule and the spectral gate had been frozen. Each holdout block retained its original recording identifier so that the coverage review could be repeated against the gauge log.

**M05.** We measured spectral contrast over 250–1250 Hz using 2 s frames selected as described in [2, 3]. The spectral gate for frame $t$ is defined in Eq. (1) as $g_t = \mathbb{1}\{(E_t-B_t)/(B_t+\epsilon)>\tau\}$. Here $E_t$ is the mean band energy and $B_t$ is the median band energy in the preceding 60 s. The small positive constant $\epsilon$ protects the ratio when the recorder gain drops. A candidate onset required three consecutive frames with $g_t=1$.

**Figure 1.** Synchronization and matching for a flow pulse in a calibration reach. Panel A shows stage at 1 Hz, the 0.06 m rise criterion and the reference onset. Panel B shows the spectral gate output and the 15 s matching tolerance on either side of that onset. The gray portion represents audio that extends beyond the gauge record and is excluded from evaluation. The example illustrates the matching rule rather than a result from a holdout block.

**M06.** The comparator was a threshold on broadband energy with the same three-frame persistence rule. Both detectors were tuned using the calibration blocks only. Each was permitted one threshold change after a first review of the development clips, and both operated on the same synchronized intervals. Inspectors were allowed to consult the gauge when adjudicating uncertain reference events, but their adjudication had to be completed before either detector was run on the holdout blocks.

## 3. Calibration observations

**C01.** The development reaches were deliberately visited at different times of day during installation, although the recorded evaluation blocks consisted of nights. During field checks, the loudest acoustic changes were frequently associated with passing vehicles and splashes against the post rather than abrupt changes in stage. Footsteps near a post created a sequence of three or more peaks and satisfied the duration criterion in some calibration files. This observation motivated a separate review of all candidate detections clustered near visits.

**C02.** The calibration material contained 108 gauge-confirmed events. Calibration operators adjusted each detector to retain at least four fifths of these events while minimizing the number of alerts sent for review. Within that constraint, the chosen settings were insensitive to small changes in recorder gain. In a set of quieter files, however, moving the background window by a few seconds altered which clips were identified as impulsive. We kept the window length fixed for the holdout evaluation and recorded the resulting alert lists separately for each detector.

**C03.** As a check on the handling of unmatched audio, we replayed one development file with the final 90 s of its gauge record removed. The exposure calculation removed the same interval from each detector’s denominator. This dry run checked a file-processing convention. It did not inform the result estimated from the final evaluation reaches.

## 4. Results on unseen reaches

**R01.** The four holdout blocks contained 36 eligible flow pulses and 51.0 common recorder-hours classified as negative. The spectral gate matched 29 flow pulses, and the energy threshold matched 27. The primary comparison used all eligible holdout time and counted 15 and 19 false alarms for the two detectors, respectively. The negative exposure was identical for the two methods because usability was decided from the gauge record before either alert list was examined.

**Table 1.** Event matching and false alarm rates in the holdout blocks.

| Detector | Matched flow pulses, n/36 | False alarms, n | False alarm rate (recorder-hour⁻¹) | Upstream low-stage false alarm rate (recorder-hour⁻¹) |
| --- | ---: | ---: | ---: | ---: |
| Spectral gate | 29/36 | 15 | 0.29 | — |
| Energy threshold | 27/36 | 19 | 0.37 | — |

**Table 1 note.** Negative exposure was 51.0 recorder-hours for each detector. An em dash marks an unavailable estimate. At the upstream reach, no low-stage interval retained a gauge trace that met the synchronization criterion.

**R02.** The paired contrast in false alarm rates, computed as the spectral gate minus the energy threshold, was −0.08 recorder-hour⁻¹ (95% CI −0.24 to 0.10) and was not significant at the 0.05 level. The point estimate was lower for the spectral gate, although its interval remained compatible with a small increase. The matched-event counts in Table 1 are descriptive. We did not use them to test whether recall was equivalent across detectors.

**R03.** The energy threshold detected two gauge-confirmed events that the spectral gate missed, both at the downstream holdout reach. Both candidate traces were weak at the recorder, even though both rises satisfied the gauge definition. Conversely, the spectral gate detected four events missed by the energy threshold. These comparisons account for the difference of two in the matched-event totals. The alerts never crossed the daily review limit set by the field team on the nights for which complete records were available.

**Figure 2.** False alarms by detector and holdout block. Open circles indicate the energy threshold and filled circles indicate the spectral gate. Horizontal position identifies the block rather than the magnitude of its flow pulse peaks. Rates are expressed per recorder-hour of gauge-confirmed negative exposure. The dashed line marks the operational review threshold described in [4].

## 5. Interpretation and transfer

**D01.** The lower point estimate for false alarms may reflect attenuation of short broadband disturbances by the spectral gate. An alternative is that the selected band happened to overlap a quieter part of the spectrum at the two new reaches. The present data do not distinguish these explanations. We also did not estimate how often recordings from individual storms would reach the electronics’ clipping limit under a different installation height.

**D02.** Transfer should therefore be evaluated with a new holdout block design when bank material, microphone placement or flow regime changes. Although the two detectors were compared at the same reaches, the study did not sample Boulder Fork, where a stepped bed produces a persistent splash signature. Results for that reach cannot be inferred from the absence of false alarms during any one quiet night here. Manual confirmation remains necessary for candidate clips whose gauge trace is incomplete.

**D03.** For a field team using audio to triage uploads, a spectral gate may provide a compact first pass for flow pulse review. The available comparison does not establish a decrease in false alarms, even though the point estimate favors the gate. Future work should evaluate additional unseen reaches and report both negative exposure and the number of independent deployments, so that the apparent precision of a rate is not mistaken for evidence of geographic transfer.

## References

1. [1] Preece, F. and Lowen, S. (2020). Repeat visits in fixed-station river acoustics. *Field Signal Methods*, 12, 44–58.
2. [2] Sato, M. and Kelm, A. (2021). Aligning unattended audio and water-level loggers in catchment surveys. *River Instrumentation Reports*, 6, 101–114.
3. [3] Danvers, J. (2022). Window length and local spectral contrast in compact outdoor recorders. *Journal of Environmental Audio*, 9, 77–89.
4. [4] Alder Basin Acoustic Observatory (2023). *Nightly clip review protocol*. Technical note 23-04.
