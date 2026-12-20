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
