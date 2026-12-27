# V8.5 benchmark raw evidence manifest

Raw measurements and logs stay outside the repository, in the campaign evidence store. This
file names each one with its size and SHA-256, so a copy can be checked against it.

- Paths are relative to the store root.
- All files are local WSL2 measurements unless named as hosted. They are provisional.
- Excluded: sessions aborted under V85-D03, kept in `m08/client/aborted/` and never reported;
  scratch builds; patch scripts.

| Directory | Contents | Used by |
|---|---|---|
| `baseline/` | V8.4 host-path baseline (M01) | Implementation register, performance snapshot |
| `m03/` | Data plane differential, sanitizer and planted-defect logs | Traceability matrix M03–M05 |
| `m08/client/` | Paired capture benchmark sessions (`*.jsonl`, raw rounds) and reports; `source-r4*.txt` hold the source SHA and library hashes before and after the run | Capture bottleneck analysis §2, §5.1 |
| `m08/hostpath/` | Loopback stress per wake policy, with summary | Capture bottleneck analysis §5.2 |
| `m08/verify/` | Full suite, sanitizer and planted-defect logs (r2 is the passing run for b2e873e) | Defect register D06–D08 |
| `m08/*.py`, `m08/*.txt` | Profiling scripts and their outputs (thread split, producer offer timing) | Capture bottleneck analysis §3 |
| `m14/` | Verification tooling runs | Traceability matrix M14 |
| `plan/` | Text extracted from the master plan PDF | Traceability matrix |
| `m16-node20-*.txt` | Node 20 annotation counts from hosted runs | Implementation register, investigations |
| `d14/` | Full local suite after the V85-D14 fix | Defect register D14 |
| `m14-tsan/` | TSan with two planted races, ASan/UBSan, queue model at 10 offers and bound 4, full suite | Verification report; queue and ownership contract |
| `m14-compat/` | V8.4 ↔ V8.5 capture-file compatibility, and the recording sequence scan | Compatibility matrix; defect register D17 |
| `perf-final/` | Same-day host-path comparison, V8.4 4898118 against b9a3b6f, two alternating passes | Performance comparison report §1–§2 |
| `perf-final/stage-timing/` | Interleaved stage-timing ablation at b9a3b6f | Performance comparison report §2; defect register D18 |
| `scripts/` | The scripts that produced the files above (`perf_compare.sh`, `ablate_stage_timing.sh`, `compat_v84_v85.sh`, `record_gaps.sh`, `perf_summary*.py`, `perf_integrity*.py`) | Reproduction |
| `final-2b2ea5c/` | Failed job logs of candidate 1 and the V85-D19 timing measurement | Defect register D19; hosted CI report |
| `final-13ec681/` | Candidate 2: job conclusions, annotation counts, fuzz log, qualification evidence (`summary/`, with its own SHA256SUMS) and the six distribution files (`dist/`) | Hosted CI report; distribution manifest; final go/no-go report |
| `a0/o2b/`, `a0/client_*`, `a0/writer_*`, `a0/publish_*` | O2 decomposition and the four option B runs (r1, r2, r4 failed; r3 invalid) | A0 findings, O2 |
| `a0/o2-confirm/` | The confirmatory run at 67c455f: raw rounds, verdict, load monitors, health snapshots | A0 findings; A0 gate report |
| `a0/d18-paced-3000/`, `a0/d18-paced-3000-batch/` | V8.4 against V8.5 at 3,000 events/s, before and after option B, with outside load for the second | A0 findings, D18 |
| `a0/d22-p50/` | `immediate` against `batch` in the same code | A0 findings, D22 |
| `a0/d13-burst/` | Burst workload repeated | Research report §9 |
| `a0/topology/` | Native transport feasibility prototype: source and results | Native runtime ADR |
| `a0/d20/` | V85-D20 and V85-D21: reproduction runs, bytecode comparison, failed hosted logs | Defect register |
| `a0/kill-loss.txt`, `a0/compat-de2de73.json` | Process-kill loss, and V8.4 file compatibility, with the batching default | A0 gate report |

## Files

| Path | Bytes | SHA-256 |
|---|---|---|
| `baseline/hostpath-v84.json` | 19,525 | `f2d0afa66ba14e9b302a395170c507433911ba38984e212f58ff24183412dab6` |
| `baseline/hostpath-v84.log` | 3,021 | `87b1a179df864c388029114a6f0f9d420c66af6634e8b07ea4fd801357f29d0f` |
| `baseline/suite-v84.log` | 5,121 | `ad54e10baff19bd71074753ec7f15dea629f39b78e9356a29201ce7d8f88122a` |
| `m03/.coverage-2` | 634,880 | `34aa29328e6662cc42a5bbd0244222f22a8ab810006e803d213063e577889237` |
| `m03/coverage-2.json` | 663,915 | `4d2d52543f0dcdc2aeecbc69362d863f48872add5ce6ad8c60ffa3dafd529f2d` |
| `m03/hostpath-checkpoint-1.json` | 38,276 | `b9dffb1346997df0d16fe2455192756819accbbfb9c5cbad7ef80f9c97ad14f8` |
| `m03/hostpath-checkpoint-1.log` | 6,026 | `2be29604309bdb71f29b9cccc5e32a4a0d4cdc7b30bd1f18dff436fb7dfd50d5` |
| `m03/hostpath-native.json` | 38,228 | `6f31ad5c5a9e68419d306793d03d143c1c2d7fc8741fbd3c07ee94fb5446c908` |
| `m03/hostpath-native.log` | 6,030 | `9b5b7ae1e6ac7fa721898bed387368661fd3a0c384834e15b0a37fb171dd851d` |
| `m03/mutants/mutants.json` | 3,288 | `4ec73597250a3bb890e34acf880a5f856fdcbed6e418ae6f7ac1d3a178e43203` |
| `m03/mutants.py` | 2,796 | `a6d505301785696566001eeb193ce6378c83caec0fedb3f77af804abdd780060` |
| `m03/suite-checkpoint-1.log` | 5,167 | `dbe21cda9b9764e2284e6b627f57d975975b261e6a680c75a5980228fac5e48f` |
| `m03/suite-checkpoint-2.log` | 5,172 | `9327f5c985a91ca2bd3a0ff5ba2416ef843a36b8eb2924d6836968bef3d86718` |
| `m03/suite-coverage-1.log` | 2,919 | `0380a447d375a93a29d3bf704dfaf19b8a1e45c36206d26a3ec21fd6e2057e49` |
| `m03/suite-coverage-2.log` | 5,168 | `3ca514d9fcb081726234b3b2744f2f9736109fcf307a5ff668297811f9c3b636` |
| `m03/suite-native-auto-2.log` | 10,441 | `cdb7909d97041635e90f8253169b3bff6784d47c927bfb7247dd9bf6d5f7ce00` |
| `m03/suite-native-auto-3.log` | 5,165 | `8d13d82573062c4ccaae0e3f962c6fe676e95729b77d483d9dcad696845ff18a` |
| `m03/suite-native-auto.log` | 8,025 | `65f301096ce2421d873643efe09c09d26d86691e275548999d0dccc3af3cc13e` |
| `m08/capture-suite-r2.log` | 422 | `42f26173ef175b9bde6299f081b948437235837d795f5777f4b6880128b30580` |
| `m08/client/r4-adaptive-64-10000-report.json` | 10,102 | `599ce76322f61af43ede87740b421bfcb8394105890feea85ec5660f9bc121ad` |
| `m08/client/r4-adaptive-64-10000.jsonl` | 24,520 | `d166c957890e523fd7a0e960c518f4c7754236145f25085e8719300ad212c18d` |
| `m08/client/r4-adaptive-64-10000.log` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `m08/client/r4-batch-16-2000-report.json` | 10,114 | `140ca515780eaa04089749d7b471bba0b53d2aab3f40b80a2415a39071a2f334` |
| `m08/client/r4-batch-16-2000.jsonl` | 24,357 | `b5ee86dfc7abfee7cb1ce5f7252bcb8a0e132bddeb8caeff7e51be74acc3cb49` |
| `m08/client/r4-batch-16-2000.log` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `m08/client/r4-batch-64-10000-report.json` | 10,150 | `f3e8e9203c1eb3ed01b8891dd8f833408597d40d8999c458ce1993356dfa4d9d` |
| `m08/client/r4-batch-64-10000.jsonl` | 24,571 | `57da6d5940b4f1af83a86952906b179a094d49564abc57a2a81899aacbb1e71b` |
| `m08/client/r4-batch-64-10000.log` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `m08/client/r4-immediate-report.json` | 10,155 | `eb2f096467dad338b68053f836da811de2489224945ba439e420c01b5e677a2e` |
| `m08/client/r4-immediate.jsonl` | 24,436 | `53730d1901e10a57c12da2873a2e1cdfaf1dbf97f1797c244f1e8f5414159fcd` |
| `m08/client/r4-immediate.log` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `m08/client/r4-summary.txt` | 12,649 | `4e6c45dba66f310ca53dfbada51838424d41e6cb5398b3a8ae3122a9a45a8240` |
| `m08/client/source-r3.sha256` | 260 | `d4a0366ef1d00ed5c1ae3c7846a3426a376f7787b8b7bd47f05413e66f51a037` |
| `m08/client/source-r4-after.txt` | 233 | `e648ba8742e45cbe8eb5815ce01f6911f867af51fc8cd8f9e010d0c229296e1e` |
| `m08/client/source-r4.txt` | 233 | `e648ba8742e45cbe8eb5815ce01f6911f867af51fc8cd8f9e010d0c229296e1e` |
| `m08/client/v85-0cdd01f-report.json` | 7,944 | `0b403347e1205d221f52611d243df338b7a4bfcb08e10a0298d86266e11ac10e` |
| `m08/client/v85-0cdd01f.jsonl` | 16,924 | `a4574b2280e3647689d0fe287d82d0172fcb8d7303d036bbfcdefce4e1edb567` |
| `m08/hostpath/adaptive-64-10000.json` | 23,300 | `2b1bfebcbbb8e0a58d6700d2daef00154af7c6b6ae7bea50aafa9b00bb08712e` |
| `m08/hostpath/adaptive-64-10000.log` | 2,921 | `7668e8c8cd38d957478c0f5fcb2d7b5263685d2f99daa4a3ff3240eae29e5c05` |
| `m08/hostpath/batch-64-10000.json` | 23,267 | `fee2153591ffaa323ccdda193269dc79063068dc0fae7fe4e60e962877c13290` |
| `m08/hostpath/batch-64-10000.log` | 2,917 | `90838d4f245d998d54da881f6916c731f478eb8cb59ae04308d97aec7c61c352` |
| `m08/hostpath/immediate.json` | 23,251 | `4c55a715b307df6f3237192ab61abd9068bb90b963c392f4f9cb8cbdc0ce2eb7` |
| `m08/hostpath/immediate.log` | 2,924 | `7dd06cf2a17ae5af92b547c4d778749fa84abe6ee6c6faedd1cb4537e4472ccc` |
| `m08/hostpath/source.txt` | 150 | `85f495569bb300e8514b5def29f6aed02d248ece2082a06b208b51808a8700a4` |
| `m08/hostpath/summary.txt` | 1,112 | `03dcf1ba55f7ce0914b2dcb7281642594eb03ac057dd4a86c2f17d0f7340e3c6` |
| `m08/offer_timing-b2e873e.txt` | 498 | `6d692db8f393e8166198abcc123027c1089e1bb1fb064347ea5b7f887b38ef56` |
| `m08/offer_timing-batch64.txt` | 533 | `40c7868c5302dbcce64cc74d98066b4fbb761eb61bb72e3d517853dc1d72c66d` |
| `m08/offer_timing.py` | 2,985 | `7825d1df0a716c8c5d5968bbc10585041f35254ef96ce429c989ca81a4ffd052` |
| `m08/summarize_hostpath.py` | 1,496 | `021c09b30b8fbb7f7ddab691f2655a1a2e9dd4c74e7442f8d4f81d8c49f79522` |
| `m08/summarize_r4.py` | 1,297 | `9555c99e5105d33f33e7aea444d00752f83806bda9227cff10be7c16e7781905` |
| `m08/thread_split-b2e873e.txt` | 1,251 | `c3b02fd678d0f1e96585714c0ae5daad1979034738dd0f2e1a57786115aa19e0` |
| `m08/thread_split.py` | 3,015 | `ca6771849250fcf3cce86662aa5c94de1bfc928171b5c7ebef7c79a22bad320b` |
| `m08/verify/checks-defects` | 19,155 | `330412c3829355f13fd1f907570f67240d1a0321ebc0366fbd18ac9367d25bed` |
| `m08/verify/checks-sanitizers` | 806 | `af94bbe672f6762f9c20445699fe43e17cc82565e57034c9c9c9ad8458bb65ca` |
| `m08/verify/defects.log` | 9,278 | `8a61acefe8023bd84dfd9afd89023fc970b616865067a8d3c19225dc3500d315` |
| `m08/verify/full-suite.log` | 7,077 | `ba7839102fb8f908942fe448dc368e2cdea12ea0b07bea3dff245f3d24703676` |
| `m08/verify/r2/checks-defects` | 19,901 | `38c6ecb1e4e8b7a84ca918f3272cc83d397f5b8c6f1b635107b99877d12d5138` |
| `m08/verify/r2/checks-sanitizers` | 787 | `319209301898ad84156227c20b01daf0557ee4db96a9a1b96fe975f7208689af` |
| `m08/verify/r2/defects.log` | 8,161 | `3ee508511a07a14d03028e7845d7adae4db195cf623a203ec16b0c7a62ef8a5d` |
| `m08/verify/r2/full-suite.log` | 5,205 | `66bff857d1cb802742351a090e8fbe4b98202a8080d811d11316fc25680dd63d` |
| `m08/verify/r2/sanitizers.log` | 413 | `fd7865206049fe8dd216c4569b8468c33617ff86ddcd3cf8e2360921dabea158` |
| `m08/verify/sanitizers.log` | 1,282 | `1dce11e7a5ec19bae1bbf5590a14e28bda970fa5792787db3b74c1da0e42de4d` |
| `m14/asan/libpulsebridge_dataplane.so` | 229,392 | `0888da063df047b26c8c066a11bf8a9555628af4a31cb48af0f9fa6adae42afe` |
| `m14/asan-control.txt` | 4,196 | `d26c4a6722a365643a5498ab307fd1e3eebbdfd65fc03037e19a82ee2f32dd1c` |
| `m14/asan-tests.log` | 118 | `fb3062ff5fa7a13342d22a2ea918dbb81bee380f88bf260911cd2664b705ee83` |
| `m14/defects.json` | 4,053 | `d909577cc8d1c444956924b4e62702982f13c72a4c4ab99fad3a859d18700e71` |
| `m14/sanitizers.json` | 192 | `cfcee93ab5060da4fb995caf5761cbb5d772cc75669571c06acf397b4d590a6a` |
| `plan/master-plan.txt` | 26,578 | `064e02391f4bae352ad2244c810b03db886a7b12f8b1a3ecf80694208cf26d14` |
| `m16-node20-0cdd01f.txt` | 1132 | `333a5450b18ae19d2c24175a3a5f525341eca95881b4ad4f44c75267cb2e24cc` |
| `m16-node20-main-50351582292.txt` | 689 | `a713a0fdb980eccbb97fe1f06a06f279e028b4aacca52b813fa45deb3ff5a3f7` |
| `m13/performance-1280.png` | 228,439 | `3a25eb27b5bb4f18eba8c1b44c129587be51b105fd7560d9dabfc4c39e3308aa` |
| `m13/performance-375.png` | 196,167 | `89c277638b3fdc1545d7d096630e4d40273a0e852be046dc1052cab9d91c310c` |
| `m13/census.json` | 2,165 | `b1c8c727c044cc73f60251a527d684cae37c90b7b45526a201461f5d96e3d814` |
| `m15/source.txt` | 5,444 | `42483133058c0e71573ed0ac9fbf60113cf5def293c6b2aee5329852d5f41feb` |
| `m15/runs.jsonl` | 382,614 | `4609d1979e6c028a2ae406ef5a231049851825e9290caafd3bff7352fba83d83` |
| `m15/run.log` | 2,016 | `0f7fbc49abf6f5d92327a685d2504752e6592eef35efb7a40233fa98d0f3ec69` |
| `m15/report.json` | 49,207 | `5a1261d41c5dc7de34c009f377b3e2a27989972decd43d8bca27292adbfed397` |
| `m14-fuzz-generated.txt` | 119 | `9e04182724070983cc7d54fde9ecc9b776cf14bda2523e988333ab988d13f34f` |
| `m14-wake-control/run1.json` | 579 | `d429082f16c57258f749da309a32569a9ecb98af0d3927012a91e6de3ed55d7d` |
| `m14-wake-control/run2.json` | 579 | `d429082f16c57258f749da309a32569a9ecb98af0d3927012a91e6de3ed55d7d` |
| `m14-wake-control/run3.json` | 579 | `d429082f16c57258f749da309a32569a9ecb98af0d3927012a91e6de3ed55d7d` |
| `m14-wake-control/run4.json` | 579 | `347deae5c90d035f755529578fdcae71d0c5c1c83b7c296a22de0eed6d015c00` |
| `m14-wake-control/run5.json` | 579 | `d429082f16c57258f749da309a32569a9ecb98af0d3927012a91e6de3ed55d7d` |
| `d14/full-suite.log` | 5,407 | `b2fc7ab0e47a8410dc950feac2a85611c1e453ba8a5a20cbcc8e0b6180e6bbb0` |
| `m14-tsan/full-suite.log` | 5,411 | `547a32648f63e86be0bfd116b70439133700a289c1076f603d32403745df79f0` |
| `m14-tsan/queue-model.json` | 1,468 | `00f504f919cc3e282397e82bc9464b7b06226c77745fa44113acfe40ce6fdfa7` |
| `m14-tsan/sanitizers.json` | 975 | `4c906423a3313f358bc4179eb6145bd412c97d79d4af34bee64bc5ec707df5a0` |
| `m14-tsan/sanitizers.log` | 537 | `61bd8e88c5f8d98961241910ae3e27f4bea119f1ca5d78bc9545de46ee48465c` |
| `m14-tsan/tsan.json` | 2,418 | `61484b66cc4840d8bd91dcc96bf31fe95ee06a7cb329342fb505ff24115b5515` |
| `m14-compat/record-sequence-scan.txt` | 1,022 | `02a4f5e8d72d459fad65830fda96e59bfabda4a7848278b03636f71d28db1d8e` |
| `m14-compat/v84-v85.json` | 1,329 | `5ee84db1ec32ed4f11c2c79133ff1f6432c01ea3f50ff691ea57b5597f019da1` |
| `perf-final/stage-timing.log` | 5 | `d117fa006ba9208500b2930ce69cbde436c647afa917cb7396a9bc9111a46dd2` |
| `perf-final/summary.json` | 3,995 | `c947a5f78d414bfaafb42ff2d1683d074188890224c162ca6355ab455d5b264c` |
| `perf-final/v84-pass1.json` | 19,757 | `da3a594d68bd686ff5ff6018e1ce1acf17590b666f43433bf3ac7000f1f0666b` |
| `perf-final/v84-pass1.log` | 3,017 | `d139aa48f1565abbce0820a779ce3e5a7f964aa7a21a0178068b393e360a2140` |
| `perf-final/v84-pass2.json` | 19,670 | `4492540a861b472d00c065e88c7232e551538b4d64ab11890548b68aff573b5d` |
| `perf-final/v84-pass2.log` | 3,007 | `9eb87a79ae54f9ee6a751064858c243ed5f2134f4b488ece58d13dafef7f1220` |
| `perf-final/v85-commit.txt` | 41 | `b87d23aa631a102919eae7405487209302ae1bdc1784e5a14a5bc99917f96168` |
| `perf-final/v85-dirty.txt` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `perf-final/v85-pass1.json` | 46,356 | `5b83deafbde23bd125c3e98d038ba64c9db71ce8722b0582d5b3c2f87070e6dd` |
| `perf-final/v85-pass1.log` | 6,013 | `21c590ac5adea95d5b283b411a20cd42faf45fae23ab417bf940cc2378acbba3` |
| `perf-final/v85-pass2.json` | 46,449 | `21b3589146b2c9c3419d34b9954bdd9fd9fce7b2316c3e6a28906dacd61daa35` |
| `perf-final/v85-pass2.log` | 6,028 | `cecec8a5c6a6e195fc02022006d67905be376029ce0b4893401ba59e77cc329e` |
| `perf-final/stage-timing/commit.txt` | 41 | `b87d23aa631a102919eae7405487209302ae1bdc1784e5a14a5bc99917f96168` |
| `perf-final/stage-timing/st-off-pass1.json` | 35,771 | `f046ad782b8505aae84d42dbc72134e98f2598164c0da78a097ea6ee3e6eb30a` |
| `perf-final/stage-timing/st-off-pass1.log` | 4,036 | `69f2b67dba613e1ec1934d5089abc77bc50b09179a5a03e272b876dd0f31ac0c` |
| `perf-final/stage-timing/st-off-pass2.json` | 35,848 | `207ed62f5d52a5934cfdc2b8a0ecbe3a4ad8baefb6b21d1561df6e8ae90fa32c` |
| `perf-final/stage-timing/st-off-pass2.log` | 4,060 | `5030c1c52f070e08784c998054985317a0e2b65cdd2ba51c8c55acebd863183a` |
| `perf-final/stage-timing/st-on-pass1.json` | 35,854 | `bf7ffb03d9c4ed399232a49342136bb5d57438f86973c1ef19cedc52c7072041` |
| `perf-final/stage-timing/st-on-pass1.log` | 4,041 | `a7d23fe4b4ef211fb728f121b79a06092bc48a1380fcbe351521789f88fa7bc0` |
| `perf-final/stage-timing/st-on-pass2.json` | 35,782 | `cf75fa8f9663e2c3a0e2322edf6e1738cd3abe55cd7036afb4f17dbf7aea988c` |
| `perf-final/stage-timing/st-on-pass2.log` | 4,029 | `72861543ef105940f9be6c468ddc353a92f297187900a3d86bdd07af9f623953` |
| `perf-final/stage-timing/summary-st.json` | 3,594 | `2d0a8a17d9facf6e6efa8260a12e8178992e1577727b91b77281b0badb56dcea` |
| `scripts/perf_compare.sh` | 1,890 | `70eb600c7971c4517d2db76c0bf648500a7f0eda22a7ae8f199a47a4b226a537` |
| `scripts/ablate_stage_timing.sh` | 798 | `8308fbf1386a28d3c25d8186beec3d8cc577e1794c668daf710e84b2b563b9d4` |
| `scripts/compat_v84_v85.sh` | 1,148 | `6f52001d48dcb1d832bed15f66b1eb4e98fc3e917d28969f22a08ba9769868d9` |
| `scripts/record_gaps.sh` | 1,591 | `25da2a2750613637c3e5e5db6d44f067c298a0ae4cca2b1f68d854a06c915d6f` |
| `scripts/perf_summary.py` | 1,413 | `a8f2bc3b83d9b57e34532e91de587518d9bf88c66cfc1807f56830544c83c9d5` |
| `scripts/perf_integrity.py` | 1,980 | `a61fbed3d9ea549ea4f5ec66a927f840a7841efc1021fc807009ec3826cecf83` |
| `final-2b2ea5c/arm64.log` | 282,297 | `dd18399369a3e5afe7ef3b211616de5f88a0b0089551a472e35285ca800ce8a4` |
| `final-2b2ea5c/d19-first-write.json` | 71 | `d7aa736c80fdbe39fcf5eb4fce807ae45cc3b983a380bc9296db9503caa09049` |
| `final-2b2ea5c/verify313.log` | 299,734 | `186723b0afeb6806ea4170a1b6f82304e1eb468aef45dac70b7ed1b21ab9f821` |
| `final-13ec681/jobs.txt` | 2,418 | `fe6301921254cd2404972181363e2c616c27c2a432f15e274c5fbc3cc36fd3c5` |
| `final-13ec681/node20.txt` | 1,648 | `e842319b925109194cc4178fc43613fc6f70fc820ea74bad96408ae34b136f65` |
| `final-13ec681/fuzz.log` | 21,247 | `922bfc74ac8d6dc7086c31d45359c92feb70c9d14a5676b0d015906da4d68838` |
| `final-13ec681/summary/SHA256SUMS.txt` | 11,441 | `e9db99a0c9c247c0f99c6e563c818520079f82733582f39ff7335854aeb3ea76` |
| `final-13ec681/summary/summary.json` | 575 | `647727eb1d7b9e1ce000d7cd021a3b3aed675a0f12b8514db152cea8f2ac517e` |
| `final-13ec681/dist/qualification-dist-aarch64/pulsebridge_community-8.4.0-py3-none-any.whl` | 198,139 | `cf4b37a7e67ec8694cb46a39f4270f8cf88dea6ba35624a7c67743b1a8ca3c49` |
| `final-13ec681/dist/qualification-dist-aarch64/pulsebridge_community-8.4.0-py3-none-manylinux_2_28_aarch64.whl` | 366,096 | `f9a4bc89e191f8b3a860db0ac09e8641cbd8a2da6cc0cfe043d01e379271607b` |
| `final-13ec681/dist/qualification-dist-x86_64/pulsebridge_community-8.4.0-py3-none-any.whl` | 198,139 | `826f954add18a6f74da7f8118501ce152cdbcde5eb468ff55e344dcb539c305d` |
| `final-13ec681/dist/qualification-dist-x86_64/pulsebridge_community-8.4.0-py3-none-manylinux_2_28_x86_64.whl` | 369,715 | `78b36635de25d0e410a6db8dd2f69df162f563b69c68a20b8062e9debf1d3397` |
| `final-13ec681/dist/qualification-dist-aarch64/pulsebridge_community-8.4.0.tar.gz` | 1,016,473 | `5ed5971bdafc7a8bfb7ac64b3fd2ddb1537fb491508faad61bd6044180021a0c` |
| `final-13ec681/dist/qualification-dist-x86_64/pulsebridge_community-8.4.0.tar.gz` | 1,016,577 | `8e8d16485e4ed0d8a3263651660d0544effcc4f479bc0a26ff92200de320ba70` |
| `m16-node20-b9a3b6f.txt` | 1,221 | `249ed7e1b23e3be15822c14fdeca884adba02896cab92afdf87996df85f38f11` |
| `m16-license-api.txt` | 38 | `f276a4f9c79a9453d5348d82d5ee2d3c2b0e060d80baf4e55c81a461247b3f0a` |
| `scripts/d19_first_write.py` | 922 | `1c200b7417e9fc069d2f8ba76b76409a11977564f46b2de6b3a9a2a55acded84` |
| `a0/client_ablate-aad66d9.jsonl` | 1,079 | `282717df37e439fe27a7f2be1d384f08e29871fadd65190e571c8aa7034ac28e` |
| `a0/client_ablate-floor.jsonl` | 1,555 | `43ad83b33922049962be38a2fc82b1bd66148845836665336f4cd26e92a17920` |
| `a0/client_ablate-o2step1.jsonl` | 212 | `20b57843361fcbab60eed71c5c3e4ca9244b42a061d595f13c2e48411f2af31d` |
| `a0/client_ablate.py` | 3,545 | `c4e14801ec424c6c93696e2b7437ee29d576787ab3e048a62dc286f6472be000` |
| `a0/client_split-immediate.jsonl` | 2,160 | `39cbba4b4f5a99ec2a4980d6d054fade4df9e3dc01562d9055b45c6b08d4ee02` |
| `a0/client_split.py` | 3,335 | `2c39467cb26bb2e89ddc2ce7207487f45b6e9745e4dc7ce10cbd5e0d5f5480c3` |
| `a0/compat-de2de73.json` | 1,329 | `92626bd5043e242b7451f0e0921cd1b47b7515dcee8ea7773cffed8839341351` |
| `a0/d13-burst/report.json` | 9,234 | `abd7d56cd40d813b3a6d9a565afddd682030769e9673f281d2fba9ac89559413` |
| `a0/d13-burst/run.log` | 240 | `17d525f7bd3521e1f0321cae39f1e231c399922561ca1bd4561ccaf6e94fae71` |
| `a0/d13-burst/runs.jsonl` | 54,693 | `06e2af52d5c1eb10363b5af12eb47d478e83ee3632a37e3d70ae2bef72df12a5` |
| `a0/d13-burst/source.txt` | 5,496 | `4666919f7102110667d3d2b0d3c169ae1cee8284298e5e72de2cd978a09d4ade` |
| `a0/d13-burst/top.txt` | 1,988 | `6b9dddd80e0aea9ed055f964efbb8113014f4c2e8cf6ba1e970e6a53a7936f81` |
| `a0/d18-paced-3000/evaluation.json` | 3,618 | `4d9cc66fe7f0bf6f8d3d6badd4718ba97f514a317ab71a0d27fbdb309d7e1c2b` |
| `a0/d18-paced-3000/tool.sha256` | 131 | `d4bc2fe6e8bda31445a3c18948e1f33d9b6db0836b60a06d9d8432f03da3cf4f` |
| `a0/d18-paced-3000/v84-pass1.json` | 13,375 | `e8d07b8a76c7182f12746cf5b1c87357ec0deb8a54f9e8ce607426c791dde71f` |
| `a0/d18-paced-3000/v84-pass1.log` | 2,158 | `1f2d4f2c4035799dbd6a2ca7b77338a4d703a2862dbd5658707d9c0b6851940f` |
| `a0/d18-paced-3000/v84-pass2.json` | 13,417 | `ff9971016f46c1037c773a47c666aa6f375dfe813cb6aa2f30b6fdd3d2800a45` |
| `a0/d18-paced-3000/v84-pass2.log` | 2,161 | `74b2f7d0e59c66fe43273979dd04d282dbba0c6c9653033cb6cf535e2388f885` |
| `a0/d18-paced-3000/v85-commit.txt` | 41 | `bc4bc4285d79f4676bdc5aaedf174762f3d04e09301a9b3e10171d986f77e732` |
| `a0/d18-paced-3000/v85off-pass1.json` | 15,320 | `d663009d6db0271fcbb767e03d6e6d0bce1c587ed23b048324efe966bd0e2eb5` |
| `a0/d18-paced-3000/v85off-pass1.log` | 2,154 | `10b22ad307a19a14221b3a4d19b8ba518865f1f6cd8512cdfa0fd4f6377f4d88` |
| `a0/d18-paced-3000/v85off-pass2.json` | 15,287 | `65acafe8ab8b8ad5839e73fe80db7537b6dda94fc34bef33970afc06a46f3b8f` |
| `a0/d18-paced-3000/v85off-pass2.log` | 2,133 | `cd854590c5d8256cdffe4d06ab2776be4454e3a731aa6625d9299e85be26de8f` |
| `a0/d18-paced-3000/v85on-pass1.json` | 15,316 | `89363421e5164e524f527aa6b34eef95f36db89b66dece167be9a1df18761f58` |
| `a0/d18-paced-3000/v85on-pass1.log` | 2,150 | `beca2598d14f0df479342ecd92d074e1155025fb58f2f9f6c2c70411b4461f80` |
| `a0/d18-paced-3000/v85on-pass2.json` | 15,341 | `23deeb94e8f52281fc3c224ef10702a8367e8216635987a27b9ad7540052a3d2` |
| `a0/d18-paced-3000/v85on-pass2.log` | 2,143 | `7bd4f33866c20679dd71ad744aeed4568bb38c31d56e59d94344898f8b777256` |
| `a0/d18-paced-3000-batch/evaluation.json` | 3,610 | `4e5fad56419936c6d4e30b530297a3f8551a727631def4472859f91e27e30f0b` |
| `a0/d18-paced-3000-batch/run.log` | 48 | `f6f38a24278aa61859d412d699e176289fbb643ca06dc54e7f9962f0685c579a` |
| `a0/d18-paced-3000-batch/tool.sha256` | 131 | `d4bc2fe6e8bda31445a3c18948e1f33d9b6db0836b60a06d9d8432f03da3cf4f` |
| `a0/d18-paced-3000-batch/top.txt` | 6,624 | `f92afab407e3f83072b55b271d09539721362ea35485edf412aef6ee82f15129` |
| `a0/d18-paced-3000-batch/v84-pass1.json` | 13,371 | `977be79c76d8182585ec316f016d535c64bab28a0672392d72e6aa660486a350` |
| `a0/d18-paced-3000-batch/v84-pass1.log` | 2,159 | `206902e44eb739e9a95a32ab6441e0367e8d5c0d079adce0fdac630fca574805` |
| `a0/d18-paced-3000-batch/v84-pass2.json` | 13,428 | `114534b1121c01d45bc673b7d7216d9d4608a74524ed7eda42729dfe62b56b96` |
| `a0/d18-paced-3000-batch/v84-pass2.log` | 2,168 | `9c4a718adc3bc50662c4201c44770d3e87225b0f04a44cccf5aacca3085ae834` |
| `a0/d18-paced-3000-batch/v85-commit.txt` | 41 | `18dc4c0fe45f02bd19db5ab64d2f5beaebf94b66df6d8fc792942d904dd1829d` |
| `a0/d18-paced-3000-batch/v85off-pass1.json` | 15,296 | `3ea7a1bdf3499293e1db0db417037c109882d685b5f8414d16db719f6c1bc58c` |
| `a0/d18-paced-3000-batch/v85off-pass1.log` | 2,157 | `c1b5b43a6ba4ac77943377cdeb2ce0de76b11acb05bd090606db9d5997bd9cdd` |
| `a0/d18-paced-3000-batch/v85off-pass2.json` | 15,321 | `ff1ee01caf74ccc19e7009d8af8f55e5578266b20a910f68953a4831e8251f2f` |
| `a0/d18-paced-3000-batch/v85off-pass2.log` | 2,163 | `2d94027f972a4f9b9605d59a74e45c1506f3c2c0d7ae4dbb226d54bf88d0094d` |
| `a0/d18-paced-3000-batch/v85on-pass1.json` | 15,256 | `279fca41356bd756eb699090f53c087641b172d64be957c0cad4a0b33adee966` |
| `a0/d18-paced-3000-batch/v85on-pass1.log` | 2,143 | `b7a7383070986dbe42ab76e4418d205b1352e27d676d519d4d3769d3a9211d1f` |
| `a0/d18-paced-3000-batch/v85on-pass2.json` | 15,294 | `8e2d418901f32a6f9bca7ca4b1d17689ce9538c1471e5c7258fd80d9eea4aa2e` |
| `a0/d18-paced-3000-batch/v85on-pass2.log` | 2,135 | `74a6db62847fc74e9598d52defad7aa563856d8eb43e9a3695b72fe8d340d903` |
| `a0/d18-paced-3000-batch/when.txt` | 93 | `baef21b492d6033926a67c993911c047e34b360c782beccd23715c5c5b976225` |
| `a0/d20/.cov-new-batch` | 159,744 | `7ced711a0026181ccd64c3f3392699684d38594a3c757a7322ac63b7cbb16608` |
| `a0/d20/.cov-new-batch-b` | 159,744 | `d76fbd2c5eaaf9f45ea7b58d9e178eef2de35909f20e2f78dda8e0fad4af49f9` |
| `a0/d20/.cov-new-immediate` | 159,744 | `0341053aa4d1717f8b61873433415c6070fdfd7258fb05f97f87fee539036f70` |
| `a0/d20/.cov-old` | 155,648 | `54be4945ae60840d931168586dff4b0aa193c94cee887e2693b6226d5f30b1c4` |
| `a0/d20/cov-new-batch-b.json` | 240 | `d8fb6a218ceea7b0695e9a0f03be1a9a24b66ca71b4d7c03490b155cad415600` |
| `a0/d20/cov-new-batch.json` | 238 | `764bda68d65da1a29feddfca23f7e4ef1b1655d79754f5e0cec9bf7eb7ea5db4` |
| `a0/d20/cov-new-immediate.json` | 246 | `091e8bab4ca58ba07b85aca3656e1b5dc63c945e513dbd9d78121d003171756b` |
| `a0/d20/cov-old.json` | 229 | `1a3ef0cfaa68a20df905b8c2b7492fb08cc839337097a41a1d1f902bd51ddb3f` |
| `a0/d20/cpu4-batch-a.json` | 244 | `a7145bdd4fb7a7975de5e12412a8d3edd86b8c099eb37228cedf9dfd4b31123c` |
| `a0/d20/cpu4-batch-b.json` | 244 | `949b03ea15b9685d6a0280df7790d17bfa6c8e277579095dce625102bba4d903` |
| `a0/d20/cpu4-imm.json` | 251 | `07182600afce04e715a7b3df6c79314c07d80109ef97c6d0dba644f14f96b90c` |
| `a0/d20/cpu4-old.json` | 233 | `7062fbd831044eeef2e9797441de1ff53494f216ffbc6c139ab2a860539cec4c` |
| `a0/d20/hosted-50660695714-156322578542.log` | 32,638 | `07036261a3208ec6e425781433e38a7cf88b711f5b88f8968008b8761127c5e7` |
| `a0/d20/hosted-50661239525-156324391626.log` | 37,228 | `7cf325e49faca6a4b7ac5a61ab1a03bdd506543b013e207879e682d96e7e96e3` |
| `a0/d20/hosted-50664195579-156333606543.log` | 35,489 | `9afe77f226f8f8991e75c5539926612f11433d727cca0ebba51952c4d19e8f4e` |
| `a0/d20/hosted-50738045313-156566649471.log` | 47,614 | `da2daffd570aba7f3c4c9ba6342ae371b4f2d2ceab22b9e13c9e878608568838` |
| `a0/d20/hosted-50738045313-156566649718.log` | 44,369 | `3989e3b6bc367fb9a51c1eb26f6f08e1f4710929feb6b050dd73be21746a914b` |
| `a0/d20/hosted-50738045365-156566649988.log` | 311,269 | `8b46ca12eeedf14677bd688c905c45d31a198e662ef8a35c492ce51d1dce2f62` |
| `a0/d20/hosted-50738045365-156566650037.log` | 64,503 | `2fc9558e69ee12b810021aee472b8babbf318d1c4ec7419cdfeb687509c1e1b9` |
| `a0/d20/hosted-50738045365-156566650059.log` | 67,236 | `edf25980b156f5746eeabe66cb30d98bfb5f01ddadc19c7e45db82640cf16d98` |
| `a0/d20/hosted-50738045365-156566650137.log` | 405,827 | `38c451ed5fbe7cd314912670f57ae47d031fdf1ac7dd47975b39d0ffd6d0bfde` |
| `a0/d20/hosted-50738045365-156566650182.log` | 405,856 | `aab8a15b9f9ac8e063399444778762cd6e1181c93876c76831425a28a4b39ac9` |
| `a0/d20/hosted-50738045365-156566650206.log` | 339,000 | `899ee1911af03c8c96c9f2220c511350a92a1023eae70f0d795c284e11e5e08e` |
| `a0/d20/hosted-50738045365-156566650214.log` | 405,857 | `5caebdb558d35cc63afcccd348d3546720fa62aa2de2dd4a720ea5345e558fec` |
| `a0/d20/hotpath-same.txt` | 449 | `d46e0e4d14fc1e89ca77976ec78d9627b13c7d8fad93798b239242d52a6ec490` |
| `a0/d20/hotpath_same.py` | 877 | `80e6634c566e49e1f510a1ec903db20091cdae843fa89523e2c29e17aff05d52` |
| `a0/d20/repro-13ec681-default-cpu1.json` | 246 | `ba07afc20d725cccaf768231d6d6a92e51fd8ff24e8b8d9d812408edcfdd3125` |
| `a0/d20/repro-13ec681-default-cpu2.json` | 246 | `ae39572e03be33edc54ef7555b0052a0fe638065b00fd8d17b29bd146e6b68c4` |
| `a0/d20/repro-67c455f-batch-cpu1.json` | 247 | `4067b74b2640eb385a59a7a4affb95ee455d331ad77b86475a6e33c0a8b75ca1` |
| `a0/d20/repro-67c455f-batch-cpu2.json` | 246 | `b63c1dd741addc7b6d4867bbe4dea74b57860670e75497954b0e491382654410` |
| `a0/d20/repro-67c455f-immediate-cpu1.json` | 256 | `84d116b8a32886cc1aba394de8de0f6e5bd531485290e4d1239c409d7fd3435a` |
| `a0/d20/repro-67c455f-immediate-cpu2.json` | 252 | `78dea06b1aeb065eef3502fa247447e9922b33db54e3f0e81beceb5296338b8e` |
| `a0/d20/run_cov.sh` | 461 | `e0e04080354fe7ec76fb85f97ed69a8cfe7a39a311816c1ed0003d274ff615d7` |
| `a0/d20/shared-batch-1.json` | 247 | `63a372af701166bd3b744238a624b6386fb6bd3c67553ac1318c5eeec4543253` |
| `a0/d20/shared-batch-2.json` | 247 | `0535fe3100108af431fca6023bd718b9e6bd31cdea2ea5a573d8e2a7746101cb` |
| `a0/d20/shared-batch-3.json` | 246 | `eb14222372a86eb67c55b76149fc0c1537026048bc57e518bcc35638d04cf777` |
| `a0/d20/shared-imm-1.json` | 253 | `ec3bef124a9332bf6e6d49bcc3366f6834dd4067000859f33ead855b05ae333d` |
| `a0/d20/shared-imm-2.json` | 254 | `cd008293132ba3336a09dd80b823fc6fcf5fd5de6efc06254e8c9e9a73c71c4d` |
| `a0/d20/shared-imm-3.json` | 255 | `e522611e27cd399aede82377f423a68aa354964c1d30e9e56ea598adf68e8ef7` |
| `a0/d20/shared-old-1.json` | 237 | `78f90fe17f09af5bd560843e8ca361161469ece45228c1fde5fabdc4dfaff251` |
| `a0/d20/shared-old-2.json` | 238 | `20ac9be450f6659ff78b1bec06d4cd73d89bb1924a8828e6fc24e7ffa1150b14` |
| `a0/d20/shared-old-3.json` | 238 | `7a6c15d264de051c4b6e67000816e0d2281fcdef6f0324fbc772bc8a5b59eb5d` |
| `a0/d22-p50/batch-1.json` | 3,858 | `ad0d4c0c3cb7ed03bbaa5781e0d6f917950b3b242ed4564e98602c70f74bd092` |
| `a0/d22-p50/batch-1.log` | 360 | `485a92a4d91efe6316df435a76a92822ce02921baa7ba653ae4154f7c7760cb6` |
| `a0/d22-p50/batch-2.json` | 3,856 | `90230549261deb3ca4d033bc1b3a6b0d748dbc97c8a6da0c9e1b1f75a8e99407` |
| `a0/d22-p50/batch-2.log` | 361 | `3fb2d2776daf4fad5410af2f6ddb70f5fc0e72b5ac661643c0ea5997724ba3cf` |
| `a0/d22-p50/batch-3.json` | 3,840 | `ff91994b43fa9af8c47aaafa55b32a88f2a871621b08e14f365c0f5f38a10dbc` |
| `a0/d22-p50/batch-3.log` | 367 | `9dd459ed90b1f7b3867a411901257a72e43772b1b3a401d28ac90a712c54b2f4` |
| `a0/d22-p50/batch-4.json` | 3,856 | `e1943b8e50ee47b74876aa01e5f6d7fabfc49686d2a827b84d2ef44455a4dc25` |
| `a0/d22-p50/batch-4.log` | 369 | `f7ba0d2d1a518bbc4d8b45bac35d59961ac4d25319a2e873257857d74b37754e` |
| `a0/d22-p50/commit.txt` | 41 | `18dc4c0fe45f02bd19db5ab64d2f5beaebf94b66df6d8fc792942d904dd1829d` |
| `a0/d22-p50/immediate-1.json` | 3,801 | `08e1cd370712b3cd7217b524c9f11405286c59da7515a4e943eeb17389510f87` |
| `a0/d22-p50/immediate-1.log` | 358 | `6837c6064941b936712430bde703a492bcfbacfaffa73b157d18deafd21f6cd6` |
| `a0/d22-p50/immediate-2.json` | 3,807 | `243725dff054afd4c18f2307b6f8243dbee90d9106d249eea805283ef28b9882` |
| `a0/d22-p50/immediate-2.log` | 364 | `91fb0fd7bcaa75c76bb0c20f03c27fd865b238fbc3b33783f3387369996c27b2` |
| `a0/d22-p50/immediate-3.json` | 3,815 | `0378e3a4a8c156f5910649ef93588389a063f6a8fdeb4cb8a7de19cc7cb0da94` |
| `a0/d22-p50/immediate-3.log` | 364 | `870ce7a90b495d1fd51caa416a1b552974dd8a47858f67ad9e89bbaadab4a601` |
| `a0/d22-p50/immediate-4.json` | 3,802 | `f1adefa7e38076b034a42f5dd0b551751d79a29ed72a1239a1287c04df391b20` |
| `a0/d22-p50/immediate-4.log` | 351 | `3140158387bea3e21cf2cf458c31eae21f8c8c02c0e4e783b8cf0b32a6131b52` |
| `a0/d22-p50/when.txt` | 216 | `91e8b6e8f85bdf704882a452df0035e85901c7310f16e72bea2704831bc619a3` |
| `a0/kill-loss.txt` | 154 | `024f589e380add27db2e19ddef2b9230c9b39539518bf788f5b2851f3cea5a46` |
| `a0/o2-confirm/bench-root-pid.txt` | 4 | `ac7f37f131c4f663c7e3411b321bc9d77245b2220171d41b9f76421ece502c69` |
| `a0/o2-confirm/concurrent-pre.txt` | 1,317 | `45377fd7011e230927e3794af063f6ce83a958eb47128ece0d7bd51bc03466d2` |
| `a0/o2-confirm/default-confirm-report.json` | 10,154 | `a6dbc0b9f429107889bdb16e21d6b5dfbbeedf9efea2ca0897840aae906417db` |
| `a0/o2-confirm/default-confirm.jsonl` | 24,455 | `bd8ed499c933d4a5388ad67a3a5b17772043b72b11cc932c619a37e93bd7f20c` |
| `a0/o2-confirm/health-win-post.txt` | 970 | `9bdde89300353c322173e2d96577c88eda9224c118f55f33bfbdbaa7b6e49cdf` |
| `a0/o2-confirm/health-win-pre.txt` | 966 | `5d6a715ebc6b3cc041f8c6495532130a808009d81178552c9a1c0e33e7e3a802` |
| `a0/o2-confirm/health-win-ready.txt` | 940 | `6d30615249875addd42e687fe9bfb6a2599bc6fdc616bf4066ef2fe9c8c95bb0` |
| `a0/o2-confirm/health-wsl-post.txt` | 505 | `02274f8a23328b0bd403007ba4f76627424b195a2db6c8c3dc59da820ddfa6e1` |
| `a0/o2-confirm/health-wsl-pre.txt` | 508 | `5cb4fcc0d9a7caa7f56a4d2ee25e58927e112a8e04b222a347dd115d8747ef7b` |
| `a0/o2-confirm/health-wsl-ready.txt` | 503 | `ddad6f7652e58750f4ac8721f9f485af33c1a699f3ad0dec1f5634b285d0a5a2` |
| `a0/o2-confirm/monitor-win.jsonl` | 4,881 | `80e9d87602ff2d981e12a2c4237519d5c7e99c8f31e98eac42ec293b6bf1e6f0` |
| `a0/o2-confirm/monitor-wsl.jsonl` | 1,280 | `0b6cca653cd961b214126decbc5f03c024d6fc670593b0372cf4de1459f3c84e` |
| `a0/o2-confirm/post-source.txt` | 217 | `d546ae8a59b7372e53df88a28557e127bb2a5fe9b357c746431d6098d01f2eda` |
| `a0/o2-confirm/pre-source.txt` | 330 | `433353347c9c04e047f37bfbf85cbf775b46b198060842c27aa946f62976b483` |
| `a0/o2-confirm/verdict.json` | 1,228 | `183810808cd805136d203aca52eca6b7f297d2a212dd549ab4d92a91c9ea5849` |
| `a0/o2b/base-commit.txt` | 41 | `3026be27ff2eb42755f796f1eb148c529103411e7e03cc8290371d203c5cba16` |
| `a0/o2b/capture-tests-r3.log` | 662 | `9b433983f56b9b85997d22ef5acb863f7dbe0376eeec45c701643e6e00d275ca` |
| `a0/o2b/client_ablate-batchdefault.jsonl` | 1,253 | `e2d3d14616d56713b3893fa703b94f7ed45c047d4384949bdccae629ef480932` |
| `a0/o2b/client_ablate-fastpath.jsonl` | 1,033 | `bc85f2bbef162c652f355fb919c91e45df2ab6cb1a780e7f78d8af474e33d410` |
| `a0/o2b/client_split-default.jsonl` | 1,674 | `72407e5291a8a073d72d05d0b3387ff54bcec44edcb31f9ef9a7d96fcaf23438` |
| `a0/o2b/client_split-fastpath.jsonl` | 2,510 | `f909e40767370c69e086ffb73f91ca2d4c8d62c5862357e0c34618c064e214c4` |
| `a0/o2b/default-r1-report.txt` | 10,149 | `e9aff45c12e49c702b948e0a839f4d1844c1fbd2893f7001a3de0cdcb3cb85ee` |
| `a0/o2b/default-r1.jsonl` | 24,525 | `bf8c0bf1d5b7e7816af5e6cd9cb6fc95a89b9afa868651a3ccf7703646d37cdf` |
| `a0/o2b/default-r2-report.json` | 10,155 | `234b03e45e333b433384521e43c76eff71d7698c158677d488baedd72d56e960` |
| `a0/o2b/default-r2.jsonl` | 24,467 | `8267cdf63d6c9c6749f8e5e814e68a2b4847b62e10e1cd7ec429997eee7ed8d3` |
| `a0/o2b/default-r3-INVALID.txt` | 349 | `6a52b6e573eaab3ea91c63fa6cfca5cbe2e8a0467242ce08fd48274875f9ae0c` |
| `a0/o2b/default-r3-report.json` | 10,166 | `539a874d9455ca0464c98bc33fa226e1c31c04b3f1fad41a66056616ddd21873` |
| `a0/o2b/default-r3.jsonl` | 24,627 | `5a5975a9be08e716bf33afde6e819be1a8bda5e70f1e6f82d24df79555cd03d6` |
| `a0/o2b/default-r4-report.json` | 10,176 | `fb64d220664ee819f9f0894957f0d7f384b5d57a0935442e1e3ce1b75f18d28e` |
| `a0/o2b/default-r4.jsonl` | 24,482 | `bde581ce0b840bdc4dfec9540da526892e188e05bacffc58b2ae4e16f5c82cc8` |
| `a0/o2b/publish_cost.jsonl` | 745 | `fa0f3570211cf93528eda5d9298d8da6bf2c16012422c84365e6eb04c7657034` |
| `a0/o2b/publish_split.jsonl` | 747 | `b0a2bed3b79de62bdf752ddd243c68ef51bffb1f9bf2217f0a44db514d2d6b5e` |
| `a0/o2b/r4-commit.txt` | 41 | `af4bc88284b5373303f6e2b63a707b9ff21c93caa8fa92eaf8c80efaeee000ca` |
| `a0/o2b/r4-load-after.txt` | 28 | `e424e341cf9530fae772b728744cfbbef084904f8aae5fc68895b0deaf960d46` |
| `a0/o2b/r4-load-before.txt` | 28 | `14a5a49a92071b8e74913e5aaae8d17775eb446afe5c598cceed81515065aa68` |
| `a0/o2b/source-diffstat.txt` | 506 | `fe6cf8dcbcbc6f355b7c9715c21c8e01e56b8a9cf99a74959058b768e185322e` |
| `a0/o2b/source-r2.diff` | 24,795 | `e39ed9a83a9494b5124fc73e2cae911109bd505853b9ed49575b9b67014d00a6` |
| `a0/o2b/source-r3.diff` | 27,708 | `a535cbfcce7a2cae2e33eea3d6f925562087b6723b6548694d74d8c8d7c6c4f0` |
| `a0/o2b/status-r2.txt` | 310 | `e6e63e10b4d0d846f100caec8ab2fffd44acd9baa5301e3a6b4a9fdb9818da2f` |
| `a0/o2b/writer_micro2.txt` | 369 | `fce9d59b5bb7dda5183a33245e1b8ace2bee2baa56f3ecd5de9edaaa02f6552a` |
| `a0/o2b/writer_profile.txt` | 2,572 | `04b29a1e3c2767469ad625ef4ae17febce03bf206222a635ede18fed161d7bc3` |
| `a0/publish_cost.py` | 1,837 | `f65ad2002002bfd90fb5b2563827576121f5a4bed2747ef521547e690e46c2b9` |
| `a0/publish_split.py` | 2,527 | `3c1816b0610d71636af760df087b344a69afffcb797148823050513aeee8d5e3` |
| `a0/topology/device.cpp` | 1,394 | `25fb289ef91696dc3c60fa18b0983ee62e40322f2cc3e1f7bb6f8547e6aa7186` |
| `a0/topology/host.cpp` | 4,365 | `882e431f1fd9bd57bca963075cd8033f0d269fab1ef3805d684629cb62f50e9b` |
| `a0/topology/probe.py` | 3,555 | `53f7787ccb839abb3a102ad47db67529b26cded6c0d360d421528643a23b7835` |
| `a0/topology/recorded.jsonl` | 7,923 | `e9cdb89d09940ae942bffc1e71431db838426e332b16dad4232c1f319a7db5b4` |
| `a0/topology/recorded.log` | 8,503 | `005cd713aad48100437c0e3ae0f87dd0a1af671a80712679b071376dfa154f00` |
| `a0/topology/smoke.jsonl` | 997 | `7cc0352b0ebde6afbe1464167301020081293a1b061a02f90d1073e5c4ec3ba2` |
| `a0/writer_micro-aad66d9.txt` | 267 | `8fad50387d44d59abba91d24170a44339b2f6458200fa16e3a6532ea7f40bf53` |
| `a0/writer_micro.py` | 2,364 | `d1a4fe1f8fe41701a15bbef5dfe69d4879a75f367e12d522b774416e224c39a6` |
| `a0/writer_micro2.py` | 1,963 | `f70caa88905f04a872f37e606a24d359d81ff112b6dfe5ca9f9e354381f01b27` |
| `a0/writer_profile.py` | 2,842 | `99db8cf2de49a095c7a02100134b71987c6421fbf08d4cd8d465a38ffaa96f93` |
| `scripts/d18_paced.sh` | 2,033 | `39167ba9ddb6b93d517af1e1c11309c4649c3f09c015a4e6a2ba974cec277ec7` |
| `scripts/d18_evaluate.py` | 1,890 | `c87f9332006fce9f2e244a3863fb3e9e07a5af6048f9c5051de5a2f0a124660a` |
| `scripts/d18_load.py` | 1,375 | `f61ac4f567fdea340caffd8a46a036534b2050567c7bdfd23bb22ded28d16ab3` |
| `scripts/a0_when_idle.sh` | 1,442 | `17c4189745fdae1ba702b3e9c68e1221d67daa76ceeeee9403d1ea381bdfae83` |
| `scripts/d13_burst_when_idle.sh` | 1,732 | `1c8132ec8724639e3e748b29acc64020bdcc10cb102976f91f988474c2360148` |
| `scripts/d13_late.py` | 800 | `aacdc5e028ea7012e09048f36a216acf03a8da0c786d508902df519c0395fb24` |
| `scripts/d22_p50_when_idle.sh` | 2,064 | `5cbb5530d02366be17bda8403b71e3937514997da3b9c789d8bccd925c25ede8` |
| `scripts/d21_window.py` | 2,138 | `2a5f8a893c4b8e9d06f0090c3670442aee4a12e2ba57b77a1eac0f7b202b7cf4` |
| `scripts/a0_kill_loss.py` | 2,079 | `725887890c1ab5500a6a9d286f4ff19528efea5b065cf6f64261940768576786` |
| `scripts/o2c_run.sh` | 1,537 | `c946fe78ef2cba1ae6efc97e4315ff234b040b18f5e0fbc5b0f54e55c77f75e1` |
| `scripts/o2c_evaluate.py` | 5,182 | `417c64f77ace8c720ecc44b8cf4dc7adf735a41abc73ff231bd022914a50e76b` |
