# Survey: can an existing public dataset replace linked sessions or prompted-liveness recordings?

Surveyed on 2026-12-01. The study needs data in which **the same person, in the same session**
provides (a) a face probe, (b) a response to this prototype's server-issued, randomised
blink/mouth/head challenge, and (c) keystroke (and ideally mouse) timing. Presentation-attack
recordings must follow the same prompts.

| Dataset | Face | Prompted liveness | Keystroke | Mouse | Same session | Access | Verdict |
|---|---|---|---|---|---|---|---|
| BiosecurID (400 subjects, 4 sessions) | photos + talking-face video | no | yes (fixed text) | no | yes | licence agreement with the BiDA/ATVS group | Closest match for F+B. It has no mouse data and no challenge prompts, and a licence must be signed by the institution, which only you can do. |
| SU-AIS BB-MAS (117 participants) | no | no | yes | yes | yes | open (CC0 metadata) | Keystroke + mouse from the same person. It has no face data, so it cannot support face/liveness fusion. A possible follow-up for a B(keystroke)+B(mouse) fusion study. |
| UMDAA / UMDAA-02 (smartphone) | front-camera images | no | touch, not keyboard | no | yes | request form | Wrong interaction modality (phone touch). Not usable for desktop keystroke/mouse. |
| Balabit Mouse Dynamics Challenge | no | no | no | yes | n/a | public GitHub | Used here for the stand-alone mouse evaluation (experiment M). |
| CMU Keystroke, LFW, NUAA | single modality each | no | CMU only | no | no (different people) | public / research | Used for stand-alone experiments only. Combining them would create chimeric identities, so they are not combined. |
| Replay-Attack, Replay-Mobile, OULU-NPU, CASIA-FASD, MSU-MFSD, SiW | video (bona fide + attacks) | **no** (subjects were not given this prototype's randomised prompts) | no | no | n/a | EULA signed by an institution | Could test only passive cues. They cannot measure completion of a randomised, server-timed challenge, and the EULA cannot be signed on your behalf. |
| AxonData face-anti-spoofing (Hugging Face, CC-BY-NC-4.0) | video, 11 spoof classes | natural blinks / head rotation, **not prompted** | no | no | n/a | non-commercial licence | Same limitation: no prompt-response alignment. |
| Published randomised challenge-response studies (e.g. IJICIC 2023) | own recordings | yes | no | no | n/a | data not released | No dataset available. |

**Conclusion.** No public dataset provides prompted, randomised challenge-response video together with
keystroke/mouse timing from the same sessions. The fusion ablation and the bona fide side of the dynamic
PAD evaluation therefore require the consented collection described in `../collection/COLLECTION_GUIDE.md`.
Everything that public data *can* support has been executed:

- experiment M: mouse (Balabit);
- experiment D: automated attacks against the real challenge using recorded NUAA print attacks and LFW photographs;
- experiment E: server latency.

Sources: [BiosecurID](https://hh.diva-portal.org/smash/get/diva2:589328/FULLTEXT01),
[BB-MAS](https://arxiv.org/pdf/1912.02736), [smartphone multimodal survey listing UMDAA](https://arxiv.org/pdf/1912.02487),
[AxonData dataset card](https://huggingface.co/datasets/AxonData/face-anti-spoofing-dataset),
[randomised challenge-response study](http://www.ijicic.org/ijicic-190208.pdf),
[Balabit](https://github.com/balabit/Mouse-Dynamics-Challenge).
