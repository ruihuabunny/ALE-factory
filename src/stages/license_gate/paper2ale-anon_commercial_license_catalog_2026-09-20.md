# paper2ale-anon: commercially usable license catalog and license gate recommendations

Checked: 2026-09-20. SPDX data version: 3.29.0; declared release date: 2026-09-16.

This catalog lists 190 SPDX identifiers, including versions and variants, not 190 unrelated license families. It covers all 141 nondeprecated OSI-approved entries in the SPDX data, another 46 nondeprecated FSF-libre entries not marked OSI-approved, and 3 separately checked content/database licenses.

This is a scoped, auditable catalog, not an exhaustive list of every commercially usable license worldwide. Custom licenses, separately purchased commercial licenses, other standard licenses, and future versions may also permit commercial use; omission does not imply prohibition. SPDX also includes licenses restricting commercial use, so the entire SPDX License List is not a commercial-use allowlist.[SPDX License List](https://spdx.org/licenses/)

“Permits commercial use” means use for commercial purposes within the rights granted by the license and in compliance with its terms. It does not mean all forms of use are permitted or that a particular repository, training workflow, or deliverable has already been reviewed. OSI states that all open-source software permits commercial use, including copyleft licenses.[OSI FAQ](https://opensource.org/faq#commercial)

## How to read this catalog

- Table A lists all entries in this SPDX dataset with `isOsiApproved == true` and `isDeprecatedLicenseId == false`. Commercial-use classification follows OSI's open-source definition; OSI status comes from SPDX metadata. This catalog has not audited every license term or claimed exact synchronization with the live OSI list.
- Table B lists all nondeprecated entries with `isFsfLibre == true` that are not marked OSI-approved. Commercial-use classification is inferred from free-license status; specific terms and applicable material must still be checked. Documentation or font licenses should not be substituted directly for software licenses.
- Table C adds licenses after separate review of official terms. Not all permit distribution of adaptations.
- SPDX deprecated is an identifier maintenance status, not invalidation of the original license or prohibition of commercial use. Old identifiers are omitted to avoid duplication; determine their versions from actual repository text and do not assume `GPL-2.0` means `GPL-2.0-or-later`.

Sources:[Official SPDX data source downloaded for this catalog](https://raw.githubusercontent.com/spdx/license-list-data/main/json/licenses.json), [Official SPDX repository](https://github.com/spdx/license-list-data), [Official OSI catalog](https://opensource.org/licenses).`main` changes; record the data version and check date when reusing it.

## Recommendations for common paper2ale-anon licenses

These are engineering policy recommendations; priority handling is not unconditional approval.

| Category | Common SPDX identifiers | Commercial-use and delivery considerations | Initial recommendation |
| --- | --- | --- | --- |
| Common permissive software licenses | `MIT`, `BSD-2-Clause`, `BSD-3-Clause`, `ISC` | Commercial use is permitted; retain copyright, license, disclaimers, and similar notices as required. BSD-3-Clause additionally prohibits endorsement using authors' names. | Prioritize explicit obligation rules |
| Apache | `Apache-2.0` | Commercial use is permitted; on distribution include the license, retain relevant notices, mark changes, and preserve applicable upstream NOTICE statements. It includes an express patent grant. | Prioritize explicit obligation rules |
| Other permissive software licenses | `0BSD`, `MIT-0`, `BSL-1.0`, `Zlib`, `NCSA`, `PostgreSQL`, `UPL-1.0`, `MulanPSL-2.0`, `BlueOak-1.0.0`, `Unlicense` | All permit commercial use, but notice retention, marking changes, and other requirements differ; MIT rules do not cover them all. | Add obligation rules individually |
| File/library-scoped copyleft | `MPL-2.0`, `LGPL-2.1-only`, `LGPL-2.1-or-later`, `LGPL-3.0-only`, `LGPL-3.0-or-later`, `EPL-2.0`, `CDDL-1.0` | Commercial use is permitted; check source obligations for distributed licensed portions, scope of changes, and LGPL library replacement/relinking conditions. These licenses have different boundaries. | Review actual use and delivery |
| GPL | `GPL-2.0-only`, `GPL-2.0-or-later`, `GPL-3.0-only`, `GPL-3.0-or-later` | Commercial use is permitted; when delivering GPL-covered code or derivatives, comply with the relevant license and source-provision obligations. This does not imply all independently generated outputs are GPL-covered. | Review delivery scope |
| AGPL | `AGPL-3.0-only`, `AGPL-3.0-or-later` | Commercial use is permitted; in addition to distribution conditions, users interacting remotely with a modified program must be offered access to corresponding source. | Review modifications, network use, and delivery |
| Content/data | `CC0-1.0`, `CC-BY-4.0` | Commercial use is permitted; CC BY requires attribution, license information, and change indications. CC0 does not grant all other rights such as patents and trademarks. | Verify each asset separately |
| Content/database share-alike | `CC-BY-SA-4.0`, `ODbL-1.0` | Commercial use is permitted; sharing adapted works or derivative databases carries relevant license obligations, with different scopes for the two licenses. | Review artifact content and distribution |
| No sharing adaptations | `CC-BY-ND-4.0` | Commercial sharing of unadapted works is permitted subject to attribution and other conditions. Version 4.0 permits creating but not sharing adapted material; it does not prohibit all internal modifications. | If delivery of adapted material is required, this license alone is insufficient |
| Database licenses | `ODC-By-1.0`, `PDDL-1.0` | Commercial use of the relevant databases is permitted; ODC-By requires attribution, and rights in individual contents may need separate checks. | Verify database and content separately |

Sources:[MIT](https://opensource.org/license/mit), [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0), [MPL FAQ](https://www.mozilla.org/en-US/MPL/2.0/FAQ/), [LGPL 3.0](https://opensource.org/license/lgpl-3-0), [AGPL 3.0](https://opensource.org/license/agpl-3.0), [CC license descriptions](https://creativecommons.org/cc-licenses/), [CC0](https://creativecommons.org/publicdomain/zero/1.0/), [Open Data Commons](https://opendatacommons.org/licenses/).

## A. All nondeprecated SPDX identifiers marked OSI-approved: 141 entries

This table includes licenses for code, documentation, fonts, hardware, and other material. Inclusion only means identifiers meet catalog criteria; it is not an paper2ale-anon automatic-approval list.

| SPDX identifier | License name | Terms |
| --- | --- | --- |
| `0BSD` | BSD Zero Clause License | [SPDX text](https://spdx.org/licenses/0BSD.html) |
| `AAL` | Attribution Assurance License | [SPDX text](https://spdx.org/licenses/AAL.html) |
| `AFL-1.1` | Academic Free License v1.1 | [SPDX text](https://spdx.org/licenses/AFL-1.1.html) |
| `AFL-1.2` | Academic Free License v1.2 | [SPDX text](https://spdx.org/licenses/AFL-1.2.html) |
| `AFL-2.0` | Academic Free License v2.0 | [SPDX text](https://spdx.org/licenses/AFL-2.0.html) |
| `AFL-2.1` | Academic Free License v2.1 | [SPDX text](https://spdx.org/licenses/AFL-2.1.html) |
| `AFL-3.0` | Academic Free License v3.0 | [SPDX text](https://spdx.org/licenses/AFL-3.0.html) |
| `AGPL-3.0-only` | GNU Affero General Public License v3.0 only | [SPDX text](https://spdx.org/licenses/AGPL-3.0-only.html) |
| `AGPL-3.0-or-later` | GNU Affero General Public License v3.0 or later | [SPDX text](https://spdx.org/licenses/AGPL-3.0-or-later.html) |
| `ALGLIB-Documentation` | ALGLIB Documentation License | [SPDX text](https://spdx.org/licenses/ALGLIB-Documentation.html) |
| `Apache-1.1` | Apache License 1.1 | [SPDX text](https://spdx.org/licenses/Apache-1.1.html) |
| `Apache-2.0` | Apache License 2.0 | [SPDX text](https://spdx.org/licenses/Apache-2.0.html) |
| `APL-1.0` | Adaptive Public License 1.0 | [SPDX text](https://spdx.org/licenses/APL-1.0.html) |
| `APSL-1.0` | Apple Public Source License 1.0 | [SPDX text](https://spdx.org/licenses/APSL-1.0.html) |
| `APSL-1.1` | Apple Public Source License 1.1 | [SPDX text](https://spdx.org/licenses/APSL-1.1.html) |
| `APSL-1.2` | Apple Public Source License 1.2 | [SPDX text](https://spdx.org/licenses/APSL-1.2.html) |
| `APSL-2.0` | Apple Public Source License 2.0 | [SPDX text](https://spdx.org/licenses/APSL-2.0.html) |
| `Artistic-1.0` | Artistic License 1.0 | [SPDX text](https://spdx.org/licenses/Artistic-1.0.html) |
| `Artistic-1.0-cl8` | Artistic License 1.0 w/clause 8 | [SPDX text](https://spdx.org/licenses/Artistic-1.0-cl8.html) |
| `Artistic-1.0-Perl` | Artistic License 1.0 (Perl) | [SPDX text](https://spdx.org/licenses/Artistic-1.0-Perl.html) |
| `Artistic-2.0` | Artistic License 2.0 | [SPDX text](https://spdx.org/licenses/Artistic-2.0.html) |
| `BlueOak-1.0.0` | Blue Oak Model License 1.0.0 | [SPDX text](https://spdx.org/licenses/BlueOak-1.0.0.html) |
| `BSD-1-Clause` | BSD 1-Clause License | [SPDX text](https://spdx.org/licenses/BSD-1-Clause.html) |
| `BSD-2-Clause` | BSD 2-Clause "Simplified" License | [SPDX text](https://spdx.org/licenses/BSD-2-Clause.html) |
| `BSD-2-Clause-Patent` | BSD-2-Clause Plus Patent License | [SPDX text](https://spdx.org/licenses/BSD-2-Clause-Patent.html) |
| `BSD-3-Clause` | BSD 3-Clause "New" or "Revised" License | [SPDX text](https://spdx.org/licenses/BSD-3-Clause.html) |
| `BSD-3-Clause-LBNL` | Lawrence Berkeley National Labs BSD variant license | [SPDX text](https://spdx.org/licenses/BSD-3-Clause-LBNL.html) |
| `BSD-3-Clause-Open-MPI` | BSD 3-Clause Open MPI variant | [SPDX text](https://spdx.org/licenses/BSD-3-Clause-Open-MPI.html) |
| `BSD-ask-to-endorse` | BSD - ask to endorse | [SPDX text](https://spdx.org/licenses/BSD-ask-to-endorse.html) |
| `BSL-1.0` | Boost Software License 1.0 | [SPDX text](https://spdx.org/licenses/BSL-1.0.html) |
| `CAL-1.0` | Cryptographic Autonomy License 1.0 | [SPDX text](https://spdx.org/licenses/CAL-1.0.html) |
| `CAL-1.0-Combined-Work-Exception` | Cryptographic Autonomy License 1.0 (Combined Work Exception) | [SPDX text](https://spdx.org/licenses/CAL-1.0-Combined-Work-Exception.html) |
| `CATOSL-1.1` | Computer Associates Trusted Open Source License 1.1 | [SPDX text](https://spdx.org/licenses/CATOSL-1.1.html) |
| `CDDL-1.0` | Common Development and Distribution License 1.0 | [SPDX text](https://spdx.org/licenses/CDDL-1.0.html) |
| `CDDL-1.1` | Common Development and Distribution License 1.1 | [SPDX text](https://spdx.org/licenses/CDDL-1.1.html) |
| `CECILL-2.1` | CeCILL Free Software License Agreement v2.1 | [SPDX text](https://spdx.org/licenses/CECILL-2.1.html) |
| `CERN-OHL-P-2.0` | CERN Open Hardware Licence Version 2 - Permissive | [SPDX text](https://spdx.org/licenses/CERN-OHL-P-2.0.html) |
| `CERN-OHL-S-2.0` | CERN Open Hardware Licence Version 2 - Strongly Reciprocal | [SPDX text](https://spdx.org/licenses/CERN-OHL-S-2.0.html) |
| `CERN-OHL-W-2.0` | CERN Open Hardware Licence Version 2 - Weakly Reciprocal | [SPDX text](https://spdx.org/licenses/CERN-OHL-W-2.0.html) |
| `CNRI-Python` | CNRI Python License | [SPDX text](https://spdx.org/licenses/CNRI-Python.html) |
| `CNRI-Python-GPL-Compatible` | CNRI Python Open Source GPL Compatible License Agreement | [SPDX text](https://spdx.org/licenses/CNRI-Python-GPL-Compatible.html) |
| `CPAL-1.0` | Common Public Attribution License 1.0 | [SPDX text](https://spdx.org/licenses/CPAL-1.0.html) |
| `CPL-1.0` | Common Public License 1.0 | [SPDX text](https://spdx.org/licenses/CPL-1.0.html) |
| `CUA-OPL-1.0` | CUA Office Public License v1.0 | [SPDX text](https://spdx.org/licenses/CUA-OPL-1.0.html) |
| `curl` | curl License | [SPDX text](https://spdx.org/licenses/curl.html) |
| `ECL-1.0` | Educational Community License v1.0 | [SPDX text](https://spdx.org/licenses/ECL-1.0.html) |
| `ECL-2.0` | Educational Community License v2.0 | [SPDX text](https://spdx.org/licenses/ECL-2.0.html) |
| `EFL-1.0` | Eiffel Forum License v1.0 | [SPDX text](https://spdx.org/licenses/EFL-1.0.html) |
| `EFL-2.0` | Eiffel Forum License v2.0 | [SPDX text](https://spdx.org/licenses/EFL-2.0.html) |
| `Entessa` | Entessa Public License v1.0 | [SPDX text](https://spdx.org/licenses/Entessa.html) |
| `EPL-1.0` | Eclipse Public License 1.0 | [SPDX text](https://spdx.org/licenses/EPL-1.0.html) |
| `EPL-2.0` | Eclipse Public License 2.0 | [SPDX text](https://spdx.org/licenses/EPL-2.0.html) |
| `EUDatagrid` | EU DataGrid Software License | [SPDX text](https://spdx.org/licenses/EUDatagrid.html) |
| `EUPL-1.1` | European Union Public License 1.1 | [SPDX text](https://spdx.org/licenses/EUPL-1.1.html) |
| `EUPL-1.2` | European Union Public License 1.2 | [SPDX text](https://spdx.org/licenses/EUPL-1.2.html) |
| `Fair` | Fair License | [SPDX text](https://spdx.org/licenses/Fair.html) |
| `Frameworx-1.0` | Frameworx Open License 1.0 | [SPDX text](https://spdx.org/licenses/Frameworx-1.0.html) |
| `GPL-2.0-only` | GNU General Public License v2.0 only | [SPDX text](https://spdx.org/licenses/GPL-2.0-only.html) |
| `GPL-2.0-or-later` | GNU General Public License v2.0 or later | [SPDX text](https://spdx.org/licenses/GPL-2.0-or-later.html) |
| `GPL-3.0-only` | GNU General Public License v3.0 only | [SPDX text](https://spdx.org/licenses/GPL-3.0-only.html) |
| `GPL-3.0-or-later` | GNU General Public License v3.0 or later | [SPDX text](https://spdx.org/licenses/GPL-3.0-or-later.html) |
| `HPND` | Historical Permission Notice and Disclaimer | [SPDX text](https://spdx.org/licenses/HPND.html) |
| `ICU` | ICU License | [SPDX text](https://spdx.org/licenses/ICU.html) |
| `Intel` | Intel Open Source License | [SPDX text](https://spdx.org/licenses/Intel.html) |
| `IPA` | IPA Font License | [SPDX text](https://spdx.org/licenses/IPA.html) |
| `IPL-1.0` | IBM Public License v1.0 | [SPDX text](https://spdx.org/licenses/IPL-1.0.html) |
| `ISC` | ISC License | [SPDX text](https://spdx.org/licenses/ISC.html) |
| `Jam` | Jam License | [SPDX text](https://spdx.org/licenses/Jam.html) |
| `LGPL-2.0-only` | GNU Library General Public License v2 only | [SPDX text](https://spdx.org/licenses/LGPL-2.0-only.html) |
| `LGPL-2.0-or-later` | GNU Library General Public License v2 or later | [SPDX text](https://spdx.org/licenses/LGPL-2.0-or-later.html) |
| `LGPL-2.1-only` | GNU Lesser General Public License v2.1 only | [SPDX text](https://spdx.org/licenses/LGPL-2.1-only.html) |
| `LGPL-2.1-or-later` | GNU Lesser General Public License v2.1 or later | [SPDX text](https://spdx.org/licenses/LGPL-2.1-or-later.html) |
| `LGPL-3.0-only` | GNU Lesser General Public License v3.0 only | [SPDX text](https://spdx.org/licenses/LGPL-3.0-only.html) |
| `LGPL-3.0-or-later` | GNU Lesser General Public License v3.0 or later | [SPDX text](https://spdx.org/licenses/LGPL-3.0-or-later.html) |
| `LiLiQ-P-1.1` | Licence Libre du Québec – Permissive version 1.1 | [SPDX text](https://spdx.org/licenses/LiLiQ-P-1.1.html) |
| `LiLiQ-R-1.1` | Licence Libre du Québec – Réciprocité version 1.1 | [SPDX text](https://spdx.org/licenses/LiLiQ-R-1.1.html) |
| `LiLiQ-Rplus-1.1` | Licence Libre du Québec – Réciprocité forte version 1.1 | [SPDX text](https://spdx.org/licenses/LiLiQ-Rplus-1.1.html) |
| `LPL-1.0` | Lucent Public License Version 1.0 | [SPDX text](https://spdx.org/licenses/LPL-1.0.html) |
| `LPL-1.02` | Lucent Public License v1.02 | [SPDX text](https://spdx.org/licenses/LPL-1.02.html) |
| `LPPL-1.3c` | LaTeX Project Public License v1.3c | [SPDX text](https://spdx.org/licenses/LPPL-1.3c.html) |
| `MirOS` | The MirOS Licence | [SPDX text](https://spdx.org/licenses/MirOS.html) |
| `MIT` | MIT License | [SPDX text](https://spdx.org/licenses/MIT.html) |
| `MIT-0` | MIT No Attribution | [SPDX text](https://spdx.org/licenses/MIT-0.html) |
| `MIT-Modern-Variant` | MIT License Modern Variant | [SPDX text](https://spdx.org/licenses/MIT-Modern-Variant.html) |
| `Motosoto` | Motosoto License | [SPDX text](https://spdx.org/licenses/Motosoto.html) |
| `MPL-1.0` | Mozilla Public License 1.0 | [SPDX text](https://spdx.org/licenses/MPL-1.0.html) |
| `MPL-1.1` | Mozilla Public License 1.1 | [SPDX text](https://spdx.org/licenses/MPL-1.1.html) |
| `MPL-2.0` | Mozilla Public License 2.0 | [SPDX text](https://spdx.org/licenses/MPL-2.0.html) |
| `MPL-2.0-no-copyleft-exception` | Mozilla Public License 2.0 (no copyleft exception) | [SPDX text](https://spdx.org/licenses/MPL-2.0-no-copyleft-exception.html) |
| `MS-PL` | Microsoft Public License | [SPDX text](https://spdx.org/licenses/MS-PL.html) |
| `MS-RL` | Microsoft Reciprocal License | [SPDX text](https://spdx.org/licenses/MS-RL.html) |
| `MulanPSL-2.0` | Mulan Permissive Software License, Version 2 | [SPDX text](https://spdx.org/licenses/MulanPSL-2.0.html) |
| `Multics` | Multics License | [SPDX text](https://spdx.org/licenses/Multics.html) |
| `NASA-1.3` | NASA Open Source Agreement 1.3 | [SPDX text](https://spdx.org/licenses/NASA-1.3.html) |
| `Naumen` | Naumen Public License | [SPDX text](https://spdx.org/licenses/Naumen.html) |
| `NCSA` | University of Illinois/NCSA Open Source License | [SPDX text](https://spdx.org/licenses/NCSA.html) |
| `NGPL` | Nethack General Public License | [SPDX text](https://spdx.org/licenses/NGPL.html) |
| `Nokia` | Nokia Open Source License | [SPDX text](https://spdx.org/licenses/Nokia.html) |
| `NPOSL-3.0` | Non-Profit Open Software License 3.0 | [SPDX text](https://spdx.org/licenses/NPOSL-3.0.html) |
| `NTP` | NTP License | [SPDX text](https://spdx.org/licenses/NTP.html) |
| `OCLC-2.0` | OCLC Research Public License 2.0 | [SPDX text](https://spdx.org/licenses/OCLC-2.0.html) |
| `OFL-1.1` | SIL Open Font License 1.1 | [SPDX text](https://spdx.org/licenses/OFL-1.1.html) |
| `OFL-1.1-no-RFN` | SIL Open Font License 1.1 with no Reserved Font Name | [SPDX text](https://spdx.org/licenses/OFL-1.1-no-RFN.html) |
| `OFL-1.1-RFN` | SIL Open Font License 1.1 with Reserved Font Name | [SPDX text](https://spdx.org/licenses/OFL-1.1-RFN.html) |
| `OGTSL` | Open Group Test Suite License | [SPDX text](https://spdx.org/licenses/OGTSL.html) |
| `OLDAP-2.8` | Open LDAP Public License v2.8 | [SPDX text](https://spdx.org/licenses/OLDAP-2.8.html) |
| `OLFL-1.3` | Open Logistics Foundation License Version 1.3 | [SPDX text](https://spdx.org/licenses/OLFL-1.3.html) |
| `OSC-1.0` | OSC License 1.0 | [SPDX text](https://spdx.org/licenses/OSC-1.0.html) |
| `OSET-PL-2.1` | OSET Public License version 2.1 | [SPDX text](https://spdx.org/licenses/OSET-PL-2.1.html) |
| `OSL-1.0` | Open Software License 1.0 | [SPDX text](https://spdx.org/licenses/OSL-1.0.html) |
| `OSL-2.0` | Open Software License 2.0 | [SPDX text](https://spdx.org/licenses/OSL-2.0.html) |
| `OSL-2.1` | Open Software License 2.1 | [SPDX text](https://spdx.org/licenses/OSL-2.1.html) |
| `OSL-3.0` | Open Software License 3.0 | [SPDX text](https://spdx.org/licenses/OSL-3.0.html) |
| `PHP-3.0` | PHP License v3.0 | [SPDX text](https://spdx.org/licenses/PHP-3.0.html) |
| `PHP-3.01` | PHP License v3.01 | [SPDX text](https://spdx.org/licenses/PHP-3.01.html) |
| `PostgreSQL` | PostgreSQL License | [SPDX text](https://spdx.org/licenses/PostgreSQL.html) |
| `Python-2.0` | Python License 2.0 | [SPDX text](https://spdx.org/licenses/Python-2.0.html) |
| `Python-2.0.1` | Python License 2.0.1 | [SPDX text](https://spdx.org/licenses/Python-2.0.1.html) |
| `QPL-1.0` | Q Public License 1.0 | [SPDX text](https://spdx.org/licenses/QPL-1.0.html) |
| `RPL-1.1` | Reciprocal Public License 1.1 | [SPDX text](https://spdx.org/licenses/RPL-1.1.html) |
| `RPL-1.5` | Reciprocal Public License 1.5 | [SPDX text](https://spdx.org/licenses/RPL-1.5.html) |
| `RPSL-1.0` | RealNetworks Public Source License v1.0 | [SPDX text](https://spdx.org/licenses/RPSL-1.0.html) |
| `RSCPL` | Ricoh Source Code Public License | [SPDX text](https://spdx.org/licenses/RSCPL.html) |
| `SimPL-2.0` | Simple Public License 2.0 | [SPDX text](https://spdx.org/licenses/SimPL-2.0.html) |
| `SISSL` | Sun Industry Standards Source License v1.1 | [SPDX text](https://spdx.org/licenses/SISSL.html) |
| `Sleepycat` | Sleepycat License | [SPDX text](https://spdx.org/licenses/Sleepycat.html) |
| `SPL-1.0` | Sun Public License v1.0 | [SPDX text](https://spdx.org/licenses/SPL-1.0.html) |
| `UCL-1.0` | Upstream Compatibility License v1.0 | [SPDX text](https://spdx.org/licenses/UCL-1.0.html) |
| `Unicode-3.0` | Unicode License v3 | [SPDX text](https://spdx.org/licenses/Unicode-3.0.html) |
| `Unicode-DFS-2016` | Unicode License Agreement - Data Files and Software (2016) | [SPDX text](https://spdx.org/licenses/Unicode-DFS-2016.html) |
| `Unlicense` | The Unlicense | [SPDX text](https://spdx.org/licenses/Unlicense.html) |
| `UPL-1.0` | Universal Permissive License v1.0 | [SPDX text](https://spdx.org/licenses/UPL-1.0.html) |
| `VSL-1.0` | Vovida Software License v1.0 | [SPDX text](https://spdx.org/licenses/VSL-1.0.html) |
| `W3C` | W3C Software Notice and License (2002-12-31) | [SPDX text](https://spdx.org/licenses/W3C.html) |
| `W3C-20150513` | W3C Software Notice and Document License (2015-05-13) | [SPDX text](https://spdx.org/licenses/W3C-20150513.html) |
| `Watcom-1.0` | Sybase Open Watcom Public License 1.0 | [SPDX text](https://spdx.org/licenses/Watcom-1.0.html) |
| `WordNet` | WordNet License | [SPDX text](https://spdx.org/licenses/WordNet.html) |
| `Xnet` | X.Net License | [SPDX text](https://spdx.org/licenses/Xnet.html) |
| `Zlib` | zlib License | [SPDX text](https://spdx.org/licenses/Zlib.html) |
| `ZPL-2.0` | Zope Public License 2.0 | [SPDX text](https://spdx.org/licenses/ZPL-2.0.html) |
| `ZPL-2.1` | Zope Public License 2.1 | [SPDX text](https://spdx.org/licenses/ZPL-2.1.html) |

## B. All remaining nondeprecated SPDX identifiers marked FSF libre: 46 entries

“Remaining” is relative to Table A and refers only to entries so marked in this dataset, not all non-OSI commercial-use licenses.

| SPDX identifier | License name | Terms |
| --- | --- | --- |
| `Apache-1.0` | Apache License 1.0 | [SPDX text](https://spdx.org/licenses/Apache-1.0.html) |
| `BitTorrent-1.1` | BitTorrent Open Source License v1.1 | [SPDX text](https://spdx.org/licenses/BitTorrent-1.1.html) |
| `BSD-3-Clause-Clear` | BSD 3-Clause Clear License | [SPDX text](https://spdx.org/licenses/BSD-3-Clause-Clear.html) |
| `BSD-4-Clause` | BSD 4-Clause "Original" or "Old" License | [SPDX text](https://spdx.org/licenses/BSD-4-Clause.html) |
| `CC-BY-4.0` | Creative Commons Attribution 4.0 International | [SPDX text](https://spdx.org/licenses/CC-BY-4.0.html) |
| `CC-BY-SA-4.0` | Creative Commons Attribution Share Alike 4.0 International | [SPDX text](https://spdx.org/licenses/CC-BY-SA-4.0.html) |
| `CC0-1.0` | Creative Commons Zero v1.0 Universal | [SPDX text](https://spdx.org/licenses/CC0-1.0.html) |
| `CECILL-2.0` | CeCILL Free Software License Agreement v2.0 | [SPDX text](https://spdx.org/licenses/CECILL-2.0.html) |
| `CECILL-B` | CeCILL-B Free Software License Agreement | [SPDX text](https://spdx.org/licenses/CECILL-B.html) |
| `CECILL-C` | CeCILL-C Free Software License Agreement | [SPDX text](https://spdx.org/licenses/CECILL-C.html) |
| `ClArtistic` | Clarified Artistic License | [SPDX text](https://spdx.org/licenses/ClArtistic.html) |
| `Condor-1.1` | Condor Public License v1.1 | [SPDX text](https://spdx.org/licenses/Condor-1.1.html) |
| `FSFAP` | FSF All Permissive License | [SPDX text](https://spdx.org/licenses/FSFAP.html) |
| `FTL` | Freetype Project License | [SPDX text](https://spdx.org/licenses/FTL.html) |
| `GFDL-1.1-only` | GNU Free Documentation License v1.1 only | [SPDX text](https://spdx.org/licenses/GFDL-1.1-only.html) |
| `GFDL-1.1-or-later` | GNU Free Documentation License v1.1 or later | [SPDX text](https://spdx.org/licenses/GFDL-1.1-or-later.html) |
| `GFDL-1.2-only` | GNU Free Documentation License v1.2 only | [SPDX text](https://spdx.org/licenses/GFDL-1.2-only.html) |
| `GFDL-1.2-or-later` | GNU Free Documentation License v1.2 or later | [SPDX text](https://spdx.org/licenses/GFDL-1.2-or-later.html) |
| `GFDL-1.3-only` | GNU Free Documentation License v1.3 only | [SPDX text](https://spdx.org/licenses/GFDL-1.3-only.html) |
| `GFDL-1.3-or-later` | GNU Free Documentation License v1.3 or later | [SPDX text](https://spdx.org/licenses/GFDL-1.3-or-later.html) |
| `gnuplot` | gnuplot License | [SPDX text](https://spdx.org/licenses/gnuplot.html) |
| `IJG` | Independent JPEG Group License | [SPDX text](https://spdx.org/licenses/IJG.html) |
| `iMatix` | iMatix Standard Function Library Agreement | [SPDX text](https://spdx.org/licenses/iMatix.html) |
| `Imlib2` | Imlib2 License | [SPDX text](https://spdx.org/licenses/Imlib2.html) |
| `LPPL-1.2` | LaTeX Project Public License v1.2 | [SPDX text](https://spdx.org/licenses/LPPL-1.2.html) |
| `LPPL-1.3a` | LaTeX Project Public License v1.3a | [SPDX text](https://spdx.org/licenses/LPPL-1.3a.html) |
| `NOSL` | Netizen Open Source License | [SPDX text](https://spdx.org/licenses/NOSL.html) |
| `NPL-1.0` | Netscape Public License v1.0 | [SPDX text](https://spdx.org/licenses/NPL-1.0.html) |
| `NPL-1.1` | Netscape Public License v1.1 | [SPDX text](https://spdx.org/licenses/NPL-1.1.html) |
| `ODbL-1.0` | Open Data Commons Open Database License v1.0 | [SPDX text](https://spdx.org/licenses/ODbL-1.0.html) |
| `OFL-1.0` | SIL Open Font License 1.0 | [SPDX text](https://spdx.org/licenses/OFL-1.0.html) |
| `OLDAP-2.3` | Open LDAP Public License v2.3 | [SPDX text](https://spdx.org/licenses/OLDAP-2.3.html) |
| `OLDAP-2.7` | Open LDAP Public License v2.7 | [SPDX text](https://spdx.org/licenses/OLDAP-2.7.html) |
| `OpenSSL` | OpenSSL License | [SPDX text](https://spdx.org/licenses/OpenSSL.html) |
| `OSL-1.1` | Open Software License 1.1 | [SPDX text](https://spdx.org/licenses/OSL-1.1.html) |
| `Ruby` | Ruby License | [SPDX text](https://spdx.org/licenses/Ruby.html) |
| `SGI-B-2.0` | SGI Free Software License B v2.0 | [SPDX text](https://spdx.org/licenses/SGI-B-2.0.html) |
| `SMLNJ` | Standard ML of New Jersey License | [SPDX text](https://spdx.org/licenses/SMLNJ.html) |
| `Vim` | Vim License | [SPDX text](https://spdx.org/licenses/Vim.html) |
| `WTFPL` | Do What The F*ck You Want To Public License | [SPDX text](https://spdx.org/licenses/WTFPL.html) |
| `X11` | X11 License | [SPDX text](https://spdx.org/licenses/X11.html) |
| `XFree86-1.1` | XFree86 License 1.1 | [SPDX text](https://spdx.org/licenses/XFree86-1.1.html) |
| `xinetd` | xinetd License | [SPDX text](https://spdx.org/licenses/xinetd.html) |
| `YPL-1.1` | Yahoo! Public License v1.1 | [SPDX text](https://spdx.org/licenses/YPL-1.1.html) |
| `Zend-2.0` | Zend License v2.0 | [SPDX text](https://spdx.org/licenses/Zend-2.0.html) |
| `Zimbra-1.3` | Zimbra Public License v1.3 | [SPDX text](https://spdx.org/licenses/Zimbra-1.3.html) |

## C. Separately checked supplemental licenses: 3 entries

| SPDX identifier | Applicable scope | Commercial-use limits and official terms |
| --- | --- | --- |
| `CC-BY-ND-4.0` | Content | Commercial sharing of unadapted works is allowed; this license does not permit sharing adaptations.[Official CC description](https://creativecommons.org/licenses/by-nd/4.0/) |
| `ODC-By-1.0` | Database | Database use, modification, distribution, and commercial use are permitted subject to attribution and other terms; individual database contents may need separate licenses.[Official terms](https://opendatacommons.org/licenses/by/1-0/) |
| `PDDL-1.0` | Database and content expressly included in the declaration | Public-domain dedication with fallback license permitting commercial use within its scope; third-party rights are not automatically covered.[Official terms](https://opendatacommons.org/licenses/pddl/1-0/) |

## Situations to avoid misclassifying

| Case | Commercial-use assessment | Recommended gate behavior |
| --- | --- | --- |
| `CC-BY-NC-*`, `CC-BY-NC-SA-*`, `CC-BY-NC-ND-*` | This public license does not grant commercial-use permission | Reject this license route for commercial production; separately verify independent commercial authorization if available |
| Custom `research-only`/`non-commercial` terms | Use is restricted according to specific terms | Do not admit merely because the project calls itself open source |
| No license found, `NOASSERTION`, or GitHub identifies `OTHER` | Unknown; commercial authorization is unproven, and `OTHER` alone does not imply prohibition | Check LICENSE, headers, subdirectory descriptions, or separate authorization; do not automatically pass while unresolved |
| `BUSL-1.1` | Business Source License; production use depends on Additional Use Grant, Change Date, Change License, and other terms | Review specific version and parameters; do not admit solely by name |
| `Elastic-2.0` | Allows many commercial uses but restricts offering specified hosted/managed services to third parties and similar activities | Review the proposed use |
| `BSL-1.0` | Boost Software License, permitting commercial use | Do not confuse with `BUSL-1.1` |
| `MIT OR GPL-3.0-only` | For the same content actually offered under this choice, one license route may be selected | Record the selected branch |
| `MIT AND GPL-3.0-only` | Both sets of license requirements must be considered | Do not select only MIT; check scope and compatibility |
| `GPL-2.0-only WITH Classpath-exception-2.0` etc. | The exception changes specific obligations | Parse the license and exception as a complete expression |
| Third-party data, papers, images, or model weights in an MIT repository | The root software license does not automatically cover these assets | Record license evidence and applicable scope for each asset type separately |

Sources:[CC license descriptions](https://creativecommons.org/cc-licenses/), [GitHub guidance on repositories without a license](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository), [BUSL 1.1 Terms](https://spdx.org/licenses/BUSL-1.1.html), [Elastic 2.0 Terms](https://spdx.org/licenses/Elastic-2.0.html), [SPDX license expressions](https://spdx.github.io/spdx-spec/v2.3/SPDX-license-expressions/).

## Minimum license gate design recommendations

First retain facts and evidence, then make admission decisions under explicit project policy. Suggested fields below are not a claim that they already exist in the repository.

| Information | Suggested fields | Purpose |
| --- | --- | --- |
| Specific license | `license_expression` | Record the complete SPDX expression or custom license reference |
| Evidence | `evidence_paths`, `source_urls`, `commit_sha` | Trace back to the actual repository version, terms, and statements inspected |
| Covered assets | `asset_scope` | Distinguish source, dependencies, data, papers, weights, etc. |
| Commercial-use result | `commercial_use_status` | `allowed / conditional / prohibited / unknown`; keep separate from admission decision |
| Intended plan | `intended_uses` | For example internal execution, modification, code distribution, image delivery, network services, and distribution of training materials |
| Conditions still to fulfill | `obligations`, `unresolved_issues` | Attribution, license retention, change notices, source provision, share-alike, etc. |
| Project admission decision | `decision`, `reason` | `allow / review / reject`; explain why current uses do or do not pass |

For an initial version, define clear obligation-handling rules for common MIT, Apache-2.0, BSD-2-Clause, BSD-3-Clause, and ISC licenses. Retain others as commercially usable candidates and gradually expand automation. Reviewing copyleft can be a project choice to reduce delivery complexity, but the reason should not be stated as “commercial use prohibited.”

For paper2ale-anon, separately verify the parent repository code, bundled/distributed dependencies and images, reused paper content, data and weights, and code snippets copied into trajectories. The first gate may explicitly record undiscovered or unverified assets; update licensing conclusions after reproduction downloads and final packaging scope are known.

Do not conclude AI training, trajectories, and model artifacts are all permitted or all subject to copyleft solely from a software license name. Assess what is actually copied, modified, or distributed and the licensed rights and specific obligations. For example, AGPL expressly connects whether output is covered to whether it constitutes a covered work; it does not automatically cover all outputs.[AGPL Section 2](https://opensource.org/license/agpl-3.0)
