"""``--packages`` after the merge verdict, and the two no-alternative-answer walks (``pipeline.py``'s selection)."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest
import yaml
from model_files import model_element_path
from model_import_support import (
    model_root_of,
    scaffold_import_project,
)
from swcraft_tools.arxml_import import run_import
from swcraft_tools.arxml_import.unresolved import CAUSE_CONFLICT, CAUSE_SELECTION
from swcraft_tools.validator import check_cross_layer_consistency

# `--packages` after the verdict

#: Two parallel copies of one type cluster; the App package's interface names
#: **both**, the shape a one-tree selection leaves a reference in. `Word` differs
#: between the trees, so both groups conflict over the whole file. Invented names only.
SELECTION_EXCLUDED_TARGET_ARXML = """<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>TreeA</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>Types</SHORT-NAME>
              <ELEMENTS>
                <SW-BASE-TYPE>
                  <SHORT-NAME>Word</SHORT-NAME>
                  <CATEGORY>FIXED_LENGTH</CATEGORY>
                  <BASE-TYPE-SIZE>16</BASE-TYPE-SIZE>
                  <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
                  <NATIVE-DECLARATION>uint16</NATIVE-DECLARATION>
                </SW-BASE-TYPE>
                <IMPLEMENTATION-DATA-TYPE>
                  <SHORT-NAME>Ratio</SHORT-NAME>
                  <CATEGORY>VALUE</CATEGORY>
                  <SW-DATA-DEF-PROPS>
                    <SW-DATA-DEF-PROPS-VARIANTS>
                      <SW-DATA-DEF-PROPS-CONDITIONAL>
                        <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/TreeA/Types/Word</BASE-TYPE-REF>
                      </SW-DATA-DEF-PROPS-CONDITIONAL>
                    </SW-DATA-DEF-PROPS-VARIANTS>
                  </SW-DATA-DEF-PROPS>
                </IMPLEMENTATION-DATA-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>TreeB</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>Types</SHORT-NAME>
              <ELEMENTS>
                <SW-BASE-TYPE>
                  <SHORT-NAME>Word</SHORT-NAME>
                  <CATEGORY>FIXED_LENGTH</CATEGORY>
                  <BASE-TYPE-SIZE>32</BASE-TYPE-SIZE>
                  <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
                  <NATIVE-DECLARATION>uint16</NATIVE-DECLARATION>
                </SW-BASE-TYPE>
                <IMPLEMENTATION-DATA-TYPE>
                  <SHORT-NAME>Ratio</SHORT-NAME>
                  <CATEGORY>VALUE</CATEGORY>
                  <SW-DATA-DEF-PROPS>
                    <SW-DATA-DEF-PROPS-VARIANTS>
                      <SW-DATA-DEF-PROPS-CONDITIONAL>
                        <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/TreeB/Types/Word</BASE-TYPE-REF>
                      </SW-DATA-DEF-PROPS-CONDITIONAL>
                    </SW-DATA-DEF-PROPS-VARIANTS>
                  </SW-DATA-DEF-PROPS>
                </IMPLEMENTATION-DATA-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>App</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>Interfaces</SHORT-NAME>
              <ELEMENTS>
                <SENDER-RECEIVER-INTERFACE>
                  <SHORT-NAME>IRatio</SHORT-NAME>
                  <IS-SERVICE>false</IS-SERVICE>
                  <DATA-ELEMENTS>
                    <VARIABLE-DATA-PROTOTYPE>
                      <SHORT-NAME>ratioA</SHORT-NAME>
                      <TYPE-TREF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/TreeA/Types/Ratio</TYPE-TREF>
                    </VARIABLE-DATA-PROTOTYPE>
                    <VARIABLE-DATA-PROTOTYPE>
                      <SHORT-NAME>ratioB</SHORT-NAME>
                      <TYPE-TREF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/TreeB/Types/Ratio</TYPE-TREF>
                    </VARIABLE-DATA-PROTOTYPE>
                  </DATA-ELEMENTS>
                </SENDER-RECEIVER-INTERFACE>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>Components</SHORT-NAME>
              <ELEMENTS>
                <APPLICATION-SW-COMPONENT-TYPE>
                  <SHORT-NAME>RatioSwc</SHORT-NAME>
                  <PORTS>
                    <P-PORT-PROTOTYPE>
                      <SHORT-NAME>pRatio</SHORT-NAME>
                      <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/App/Interfaces/IRatio</PROVIDED-INTERFACE-TREF>
                    </P-PORT-PROTOTYPE>
                  </PORTS>
                  <INTERNAL-BEHAVIORS>
                    <SWC-INTERNAL-BEHAVIOR>
                      <SHORT-NAME>RatioSwc_InternalBehavior</SHORT-NAME>
                      <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                      <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                    </SWC-INTERNAL-BEHAVIOR>
                  </INTERNAL-BEHAVIORS>
                </APPLICATION-SW-COMPONENT-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: Two independent groups; the second dangles a reference the export does not
#: declare, so a selection of the first carries nothing of it.
SELECTION_NARROWED_REPORT_ARXML = """<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>GroupA</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>uint8A</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint8</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>LevelA</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/GroupA/uint8A</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
            <SENDER-RECEIVER-INTERFACE>
              <SHORT-NAME>IGroupA</SHORT-NAME>
              <IS-SERVICE>false</IS-SERVICE>
              <DATA-ELEMENTS>
                <VARIABLE-DATA-PROTOTYPE>
                  <SHORT-NAME>level</SHORT-NAME>
                  <TYPE-TREF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/GroupA/LevelA</TYPE-TREF>
                </VARIABLE-DATA-PROTOTYPE>
              </DATA-ELEMENTS>
            </SENDER-RECEIVER-INTERFACE>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>SwcA</SHORT-NAME>
              <PORTS>
                <P-PORT-PROTOTYPE>
                  <SHORT-NAME>pA</SHORT-NAME>
                  <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/GroupA/IGroupA</PROVIDED-INTERFACE-TREF>
                </P-PORT-PROTOTYPE>
              </PORTS>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>SwcA_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>GroupB</SHORT-NAME>
          <ELEMENTS>
            <SENDER-RECEIVER-INTERFACE>
              <SHORT-NAME>IGroupB</SHORT-NAME>
              <IS-SERVICE>false</IS-SERVICE>
              <DATA-ELEMENTS>
                <VARIABLE-DATA-PROTOTYPE>
                  <SHORT-NAME>level</SHORT-NAME>
                  <TYPE-TREF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/Elsewhere/LevelB</TYPE-TREF>
                </VARIABLE-DATA-PROTOTYPE>
              </DATA-ELEMENTS>
            </SENDER-RECEIVER-INTERFACE>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>SwcB</SHORT-NAME>
              <PORTS>
                <P-PORT-PROTOTYPE>
                  <SHORT-NAME>pB</SHORT-NAME>
                  <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/GroupB/IGroupB</PROVIDED-INTERFACE-TREF>
                </P-PORT-PROTOTYPE>
              </PORTS>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>SwcB_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: Two compositions in parallel packages, each declaring an assembly connector of
#: the same SHORT-NAME. ``connectors/`` is flat, so the group's first equality
#: property is the owning composition and the pair conflicts by construction; a
#: one-package selection keeps one member. Invented names only.
SELECTION_CONNECTOR_CONFLICT_ARXML = """<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>Common</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>Word</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>16</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint16</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Level</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/Common/Word</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
            <SENDER-RECEIVER-INTERFACE>
              <SHORT-NAME>ILevel</SHORT-NAME>
              <IS-SERVICE>false</IS-SERVICE>
              <DATA-ELEMENTS>
                <VARIABLE-DATA-PROTOTYPE>
                  <SHORT-NAME>level</SHORT-NAME>
                  <TYPE-TREF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/Common/Level</TYPE-TREF>
                </VARIABLE-DATA-PROTOTYPE>
              </DATA-ELEMENTS>
            </SENDER-RECEIVER-INTERFACE>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Producer</SHORT-NAME>
              <PORTS>
                <P-PORT-PROTOTYPE>
                  <SHORT-NAME>pLevel</SHORT-NAME>
                  <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/Common/ILevel</PROVIDED-INTERFACE-TREF>
                </P-PORT-PROTOTYPE>
              </PORTS>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>Producer_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Consumer</SHORT-NAME>
              <PORTS>
                <R-PORT-PROTOTYPE>
                  <SHORT-NAME>rLevel</SHORT-NAME>
                  <REQUIRED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/Common/ILevel</REQUIRED-INTERFACE-TREF>
                </R-PORT-PROTOTYPE>
              </PORTS>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>Consumer_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>TreeA</SHORT-NAME>
          <ELEMENTS>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Top</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>cellA</SHORT-NAME>
                  <TYPE-TREF DEST="COMPOSITION-SW-COMPONENT-TYPE">/Acme/TreeA/Cell</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>cellB</SHORT-NAME>
                  <TYPE-TREF DEST="COMPOSITION-SW-COMPONENT-TYPE">/Acme/TreeB/Cell2</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
              </COMPONENTS>
            </COMPOSITION-SW-COMPONENT-TYPE>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Cell</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>producer</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/Common/Producer</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>consumer</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/Common/Consumer</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
              </COMPONENTS>
              <CONNECTORS>
                <ASSEMBLY-SW-CONNECTOR>
                  <SHORT-NAME>Wire</SHORT-NAME>
                  <PROVIDER-IREF>
                    <CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Acme/TreeA/Cell/producer</CONTEXT-COMPONENT-REF>
                    <TARGET-P-PORT-REF DEST="P-PORT-PROTOTYPE">/Acme/Common/Producer/pLevel</TARGET-P-PORT-REF>
                  </PROVIDER-IREF>
                  <REQUESTER-IREF>
                    <CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Acme/TreeA/Cell/consumer</CONTEXT-COMPONENT-REF>
                    <TARGET-R-PORT-REF DEST="R-PORT-PROTOTYPE">/Acme/Common/Consumer/rLevel</TARGET-R-PORT-REF>
                  </REQUESTER-IREF>
                </ASSEMBLY-SW-CONNECTOR>
              </CONNECTORS>
            </COMPOSITION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>TreeB</SHORT-NAME>
          <ELEMENTS>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Cell2</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>producer</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/Common/Producer</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>consumer</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/Common/Consumer</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
              </COMPONENTS>
              <CONNECTORS>
                <ASSEMBLY-SW-CONNECTOR>
                  <SHORT-NAME>Wire</SHORT-NAME>
                  <PROVIDER-IREF>
                    <CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Acme/TreeB/Cell2/producer</CONTEXT-COMPONENT-REF>
                    <TARGET-P-PORT-REF DEST="P-PORT-PROTOTYPE">/Acme/Common/Producer/pLevel</TARGET-P-PORT-REF>
                  </PROVIDER-IREF>
                  <REQUESTER-IREF>
                    <CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Acme/TreeB/Cell2/consumer</CONTEXT-COMPONENT-REF>
                    <TARGET-R-PORT-REF DEST="R-PORT-PROTOTYPE">/Acme/Common/Consumer/rLevel</TARGET-R-PORT-REF>
                  </REQUESTER-IREF>
                </ASSEMBLY-SW-CONNECTOR>
              </CONNECTORS>
            </COMPOSITION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: An application primitive is imported as a step onto the implementation type its
#: ``DATA-TYPE-MAPPING-SET`` entry names, so the closure walk must follow that entry.
#: The implementation type is declared in two parallel trees that differ under it,
#: and only the mapping-set entry says which one the selection needs. Invented names only.
SELECTION_MAPPING_SET_REACH_ARXML = """<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>Left</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>Word</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint8</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Raw</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/Left/Word</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>Right</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>Word</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>32</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint8</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Raw</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/Right/Word</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>App</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-PRIMITIVE-DATA-TYPE>
              <SHORT-NAME>Speed</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
            </APPLICATION-PRIMITIVE-DATA-TYPE>
            <DATA-TYPE-MAPPING-SET>
              <SHORT-NAME>Maps</SHORT-NAME>
              <DATA-TYPE-MAPS>
                <DATA-TYPE-MAP>
                  <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Speed</APPLICATION-DATA-TYPE-REF>
                  <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/Left/Raw</IMPLEMENTATION-DATA-TYPE-REF>
                </DATA-TYPE-MAP>
              </DATA-TYPE-MAPS>
            </DATA-TYPE-MAPPING-SET>
            <SENDER-RECEIVER-INTERFACE>
              <SHORT-NAME>ISpeed</SHORT-NAME>
              <IS-SERVICE>false</IS-SERVICE>
              <DATA-ELEMENTS>
                <VARIABLE-DATA-PROTOTYPE>
                  <SHORT-NAME>speed</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Speed</TYPE-TREF>
                </VARIABLE-DATA-PROTOTYPE>
              </DATA-ELEMENTS>
            </SENDER-RECEIVER-INTERFACE>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Sensor</SHORT-NAME>
              <PORTS>
                <P-PORT-PROTOTYPE>
                  <SHORT-NAME>pSpeed</SHORT-NAME>
                  <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/App/ISpeed</PROVIDED-INTERFACE-TREF>
                </P-PORT-PROTOTYPE>
              </PORTS>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>Sensor_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Root</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>sensor</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/App/Sensor</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
              </COMPONENTS>
            </COMPOSITION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: ``--packages App,TreeA`` EXCLUDES the singleton primitive's twin entry (it names
#: ``TreeB``'s member of a conflicting group), so the mapping layer falls back to the
#: generic entry, which names a member of a *second* conflicting group only this walk
#: can re-admit. Invented names only.
SELECTION_MAPPING_SET_FALL_BACK_ARXML = """<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>TreeA</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>WordA</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint8</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Speed</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/TreeA/WordA</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>TreeB</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>WordB</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>32</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint32</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Speed</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/TreeB/WordB</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>GenLeft</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>Octet</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint8</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Raw</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/GenLeft/Octet</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>GenRight</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>Quad</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>32</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint32</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Raw</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/GenRight/Quad</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>App</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-PRIMITIVE-DATA-TYPE>
              <SHORT-NAME>Speed</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
            </APPLICATION-PRIMITIVE-DATA-TYPE>
            <DATA-TYPE-MAPPING-SET>
              <SHORT-NAME>Maps</SHORT-NAME>
              <DATA-TYPE-MAPS>
                <DATA-TYPE-MAP>
                  <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Speed</APPLICATION-DATA-TYPE-REF>
                  <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/GenLeft/Raw</IMPLEMENTATION-DATA-TYPE-REF>
                </DATA-TYPE-MAP>
                <DATA-TYPE-MAP>
                  <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Speed</APPLICATION-DATA-TYPE-REF>
                  <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/TreeB/Speed</IMPLEMENTATION-DATA-TYPE-REF>
                </DATA-TYPE-MAP>
              </DATA-TYPE-MAPS>
            </DATA-TYPE-MAPPING-SET>
            <SENDER-RECEIVER-INTERFACE>
              <SHORT-NAME>ISpeed</SHORT-NAME>
              <IS-SERVICE>false</IS-SERVICE>
              <DATA-ELEMENTS>
                <VARIABLE-DATA-PROTOTYPE>
                  <SHORT-NAME>speed</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Speed</TYPE-TREF>
                </VARIABLE-DATA-PROTOTYPE>
              </DATA-ELEMENTS>
            </SENDER-RECEIVER-INTERFACE>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Sensor</SHORT-NAME>
              <PORTS>
                <P-PORT-PROTOTYPE>
                  <SHORT-NAME>pSpeed</SHORT-NAME>
                  <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/App/ISpeed</PROVIDED-INTERFACE-TREF>
                </P-PORT-PROTOTYPE>
              </PORTS>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>Sensor_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Root</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>sensor</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/App/Sensor</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
              </COMPONENTS>
            </COMPOSITION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: The same shape with both mapping entries naming members of **one** group, which
#: ``--packages App`` names neither of: reaching both members leaves it conflicting.
#: Invented names only.
SELECTION_MAPPING_SET_FALL_BACK_IN_ONE_GROUP_ARXML = """<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>TreeA</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>WordA</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint8</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Speed</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/TreeA/WordA</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>TreeB</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>WordB</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>32</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint32</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Speed</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/TreeB/WordB</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>App</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-PRIMITIVE-DATA-TYPE>
              <SHORT-NAME>Speed</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
            </APPLICATION-PRIMITIVE-DATA-TYPE>
            <DATA-TYPE-MAPPING-SET>
              <SHORT-NAME>Maps</SHORT-NAME>
              <DATA-TYPE-MAPS>
                <DATA-TYPE-MAP>
                  <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Speed</APPLICATION-DATA-TYPE-REF>
                  <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/TreeA/Speed</IMPLEMENTATION-DATA-TYPE-REF>
                </DATA-TYPE-MAP>
                <DATA-TYPE-MAP>
                  <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Speed</APPLICATION-DATA-TYPE-REF>
                  <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/TreeB/Speed</IMPLEMENTATION-DATA-TYPE-REF>
                </DATA-TYPE-MAP>
              </DATA-TYPE-MAPS>
            </DATA-TYPE-MAPPING-SET>
            <SENDER-RECEIVER-INTERFACE>
              <SHORT-NAME>ISpeed</SHORT-NAME>
              <IS-SERVICE>false</IS-SERVICE>
              <DATA-ELEMENTS>
                <VARIABLE-DATA-PROTOTYPE>
                  <SHORT-NAME>speed</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Speed</TYPE-TREF>
                </VARIABLE-DATA-PROTOTYPE>
              </DATA-ELEMENTS>
            </SENDER-RECEIVER-INTERFACE>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Sensor</SHORT-NAME>
              <PORTS>
                <P-PORT-PROTOTYPE>
                  <SHORT-NAME>pSpeed</SHORT-NAME>
                  <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/App/ISpeed</PROVIDED-INTERFACE-TREF>
                </P-PORT-PROTOTYPE>
              </PORTS>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>Sensor_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Root</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>sensor</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/App/Sensor</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
              </COMPONENTS>
            </COMPOSITION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: The one-group shape over a **second** conflicting group: each member of the
#: twin's group rests on its own declaration of one base-type ``SHORT-NAME``, so the
#: member the walk follows decides the base type re-admitted. ``--packages App``
#: names no member (the walk narrows it); ``--packages App,TreeA`` names one
#: (``narrow_to_selection`` keeps it by package). Invented names only.
SELECTION_MAPPING_SET_ONE_GROUP_OVER_ONE_BASE_GROUP_ARXML = """<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>BaseA</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>Word</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint8</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>BaseB</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>Word</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>32</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint32</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>TreeA</SHORT-NAME>
          <ELEMENTS>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Speed</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/BaseA/Word</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>TreeB</SHORT-NAME>
          <ELEMENTS>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Speed</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/BaseB/Word</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>App</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-PRIMITIVE-DATA-TYPE>
              <SHORT-NAME>Speed</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
            </APPLICATION-PRIMITIVE-DATA-TYPE>
            <DATA-TYPE-MAPPING-SET>
              <SHORT-NAME>Maps</SHORT-NAME>
              <DATA-TYPE-MAPS>
                <DATA-TYPE-MAP>
                  <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Speed</APPLICATION-DATA-TYPE-REF>
                  <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/TreeA/Speed</IMPLEMENTATION-DATA-TYPE-REF>
                </DATA-TYPE-MAP>
                <DATA-TYPE-MAP>
                  <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Speed</APPLICATION-DATA-TYPE-REF>
                  <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/TreeB/Speed</IMPLEMENTATION-DATA-TYPE-REF>
                </DATA-TYPE-MAP>
              </DATA-TYPE-MAPS>
            </DATA-TYPE-MAPPING-SET>
            <SENDER-RECEIVER-INTERFACE>
              <SHORT-NAME>ISpeed</SHORT-NAME>
              <IS-SERVICE>false</IS-SERVICE>
              <DATA-ELEMENTS>
                <VARIABLE-DATA-PROTOTYPE>
                  <SHORT-NAME>speed</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Speed</TYPE-TREF>
                </VARIABLE-DATA-PROTOTYPE>
              </DATA-ELEMENTS>
            </SENDER-RECEIVER-INTERFACE>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Sensor</SHORT-NAME>
              <PORTS>
                <P-PORT-PROTOTYPE>
                  <SHORT-NAME>pSpeed</SHORT-NAME>
                  <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/App/ISpeed</PROVIDED-INTERFACE-TREF>
                </P-PORT-PROTOTYPE>
              </PORTS>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>SensorBehavior</SHORT-NAME>
                  <DATA-TYPE-MAPPING-REFS>
                    <DATA-TYPE-MAPPING-REF DEST="DATA-TYPE-MAPPING-SET">/Acme/App/Maps</DATA-TYPE-MAPPING-REF>
                  </DATA-TYPE-MAPPING-REFS>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Root</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>sensor</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/App/Sensor</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
              </COMPONENTS>
            </COMPOSITION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: A **merged** one-group row both of whose members the selection names, over a
#: conflicting ``Speed`` group one **singleton** (``/Acme/Shared/Types/Level``)
#: further down. Neither ``Speed`` is in a selected package, so only the walk's
#: *reached* can re-admit one. Invented names only.
SELECTION_MERGED_ONE_GROUP_OVER_A_SINGLETON_ARXML = """<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>Bits</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>Uint16</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>16</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint16</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <SW-BASE-TYPE>
              <SHORT-NAME>Uint32</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>32</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint32</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>TreeX</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>Types</SHORT-NAME>
              <ELEMENTS>
                <IMPLEMENTATION-DATA-TYPE>
                  <SHORT-NAME>Speed</SHORT-NAME>
                  <CATEGORY>VALUE</CATEGORY>
                  <SW-DATA-DEF-PROPS>
                    <SW-DATA-DEF-PROPS-VARIANTS>
                      <SW-DATA-DEF-PROPS-CONDITIONAL>
                        <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/Bits/Uint16</BASE-TYPE-REF>
                      </SW-DATA-DEF-PROPS-CONDITIONAL>
                    </SW-DATA-DEF-PROPS-VARIANTS>
                  </SW-DATA-DEF-PROPS>
                </IMPLEMENTATION-DATA-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>TreeY</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>Types</SHORT-NAME>
              <ELEMENTS>
                <IMPLEMENTATION-DATA-TYPE>
                  <SHORT-NAME>Speed</SHORT-NAME>
                  <CATEGORY>VALUE</CATEGORY>
                  <SW-DATA-DEF-PROPS>
                    <SW-DATA-DEF-PROPS-VARIANTS>
                      <SW-DATA-DEF-PROPS-CONDITIONAL>
                        <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/Bits/Uint32</BASE-TYPE-REF>
                      </SW-DATA-DEF-PROPS-CONDITIONAL>
                    </SW-DATA-DEF-PROPS-VARIANTS>
                  </SW-DATA-DEF-PROPS>
                </IMPLEMENTATION-DATA-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>Shared</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>Types</SHORT-NAME>
              <ELEMENTS>
                <IMPLEMENTATION-DATA-TYPE>
                  <SHORT-NAME>Level</SHORT-NAME>
                  <CATEGORY>TYPE_REFERENCE</CATEGORY>
                  <SW-DATA-DEF-PROPS>
                    <SW-DATA-DEF-PROPS-VARIANTS>
                      <SW-DATA-DEF-PROPS-CONDITIONAL>
                        <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/TreeX/Types/Speed</IMPLEMENTATION-DATA-TYPE-REF>
                      </SW-DATA-DEF-PROPS-CONDITIONAL>
                    </SW-DATA-DEF-PROPS-VARIANTS>
                  </SW-DATA-DEF-PROPS>
                </IMPLEMENTATION-DATA-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>Selected</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>TreeA</SHORT-NAME>
              <ELEMENTS>
                <IMPLEMENTATION-DATA-TYPE>
                  <SHORT-NAME>Word</SHORT-NAME>
                  <CATEGORY>TYPE_REFERENCE</CATEGORY>
                  <SW-DATA-DEF-PROPS>
                    <SW-DATA-DEF-PROPS-VARIANTS>
                      <SW-DATA-DEF-PROPS-CONDITIONAL>
                        <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/Shared/Types/Level</IMPLEMENTATION-DATA-TYPE-REF>
                      </SW-DATA-DEF-PROPS-CONDITIONAL>
                    </SW-DATA-DEF-PROPS-VARIANTS>
                  </SW-DATA-DEF-PROPS>
                </IMPLEMENTATION-DATA-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>TreeB</SHORT-NAME>
              <ELEMENTS>
                <IMPLEMENTATION-DATA-TYPE>
                  <SHORT-NAME>Word</SHORT-NAME>
                  <CATEGORY>TYPE_REFERENCE</CATEGORY>
                  <SW-DATA-DEF-PROPS>
                    <SW-DATA-DEF-PROPS-VARIANTS>
                      <SW-DATA-DEF-PROPS-CONDITIONAL>
                        <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/Shared/Types/Level</IMPLEMENTATION-DATA-TYPE-REF>
                      </SW-DATA-DEF-PROPS-CONDITIONAL>
                    </SW-DATA-DEF-PROPS-VARIANTS>
                  </SW-DATA-DEF-PROPS>
                </IMPLEMENTATION-DATA-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>AppTypes</SHORT-NAME>
              <ELEMENTS>
                <APPLICATION-PRIMITIVE-DATA-TYPE>
                  <SHORT-NAME>Word</SHORT-NAME>
                  <CATEGORY>VALUE</CATEGORY>
                </APPLICATION-PRIMITIVE-DATA-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>Maps</SHORT-NAME>
              <ELEMENTS>
                <DATA-TYPE-MAPPING-SET>
                  <SHORT-NAME>Set</SHORT-NAME>
                  <DATA-TYPE-MAPS>
                    <DATA-TYPE-MAP>
                      <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/Selected/AppTypes/Word</APPLICATION-DATA-TYPE-REF>
                      <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/Selected/TreeA/Word</IMPLEMENTATION-DATA-TYPE-REF>
                    </DATA-TYPE-MAP>
                  </DATA-TYPE-MAPS>
                </DATA-TYPE-MAPPING-SET>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>Interfaces</SHORT-NAME>
              <ELEMENTS>
                <SENDER-RECEIVER-INTERFACE>
                  <SHORT-NAME>IWord</SHORT-NAME>
                  <IS-SERVICE>false</IS-SERVICE>
                  <DATA-ELEMENTS>
                    <VARIABLE-DATA-PROTOTYPE>
                      <SHORT-NAME>value</SHORT-NAME>
                      <TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/Selected/AppTypes/Word</TYPE-TREF>
                    </VARIABLE-DATA-PROTOTYPE>
                  </DATA-ELEMENTS>
                </SENDER-RECEIVER-INTERFACE>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>Components</SHORT-NAME>
              <ELEMENTS>
                <APPLICATION-SW-COMPONENT-TYPE>
                  <SHORT-NAME>Sensor</SHORT-NAME>
                  <PORTS>
                    <P-PORT-PROTOTYPE>
                      <SHORT-NAME>pWord</SHORT-NAME>
                      <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/Selected/Interfaces/IWord</PROVIDED-INTERFACE-TREF>
                    </P-PORT-PROTOTYPE>
                  </PORTS>
                  <INTERNAL-BEHAVIORS>
                    <SWC-INTERNAL-BEHAVIOR>
                      <SHORT-NAME>Sensor_InternalBehavior</SHORT-NAME>
                      <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                      <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                    </SWC-INTERNAL-BEHAVIOR>
                  </INTERNAL-BEHAVIORS>
                </APPLICATION-SW-COMPONENT-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: A **conflicting** one-group row the selection names no member of, whose **twin**
#: registers nothing: the mapping set's generic entry is ``TreeA``'s ``Ratio``, its
#: twin ``TreeB``'s, which rests on a ``SW-BASE-TYPE`` without ``BASE-TYPE-SIZE``
#: (skipped). Under ``--packages App`` only the walk can narrow the group. Invented
#: names only.
SELECTION_ONE_GROUP_WHOSE_TWIN_CANNOT_REGISTER_ARXML = """<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>Bits</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>Uint16</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>16</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint16</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>TreeA</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>Types</SHORT-NAME>
              <ELEMENTS>
                <IMPLEMENTATION-DATA-TYPE>
                  <SHORT-NAME>Ratio</SHORT-NAME>
                  <CATEGORY>VALUE</CATEGORY>
                  <SW-DATA-DEF-PROPS>
                    <SW-DATA-DEF-PROPS-VARIANTS>
                      <SW-DATA-DEF-PROPS-CONDITIONAL>
                        <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/Bits/Uint16</BASE-TYPE-REF>
                      </SW-DATA-DEF-PROPS-CONDITIONAL>
                    </SW-DATA-DEF-PROPS-VARIANTS>
                  </SW-DATA-DEF-PROPS>
                </IMPLEMENTATION-DATA-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>TreeB</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>Types</SHORT-NAME>
              <ELEMENTS>
                <SW-BASE-TYPE>
                  <SHORT-NAME>Halfword</SHORT-NAME>
                  <CATEGORY>FIXED_LENGTH</CATEGORY>
                  <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
                  <NATIVE-DECLARATION>uint16</NATIVE-DECLARATION>
                </SW-BASE-TYPE>
                <IMPLEMENTATION-DATA-TYPE>
                  <SHORT-NAME>Ratio</SHORT-NAME>
                  <CATEGORY>VALUE</CATEGORY>
                  <SW-DATA-DEF-PROPS>
                    <SW-DATA-DEF-PROPS-VARIANTS>
                      <SW-DATA-DEF-PROPS-CONDITIONAL>
                        <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/TreeB/Types/Halfword</BASE-TYPE-REF>
                      </SW-DATA-DEF-PROPS-CONDITIONAL>
                    </SW-DATA-DEF-PROPS-VARIANTS>
                  </SW-DATA-DEF-PROPS>
                </IMPLEMENTATION-DATA-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>App</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>Types</SHORT-NAME>
              <ELEMENTS>
                <APPLICATION-PRIMITIVE-DATA-TYPE>
                  <SHORT-NAME>Ratio</SHORT-NAME>
                  <CATEGORY>VALUE</CATEGORY>
                </APPLICATION-PRIMITIVE-DATA-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>Maps</SHORT-NAME>
              <ELEMENTS>
                <DATA-TYPE-MAPPING-SET>
                  <SHORT-NAME>Set</SHORT-NAME>
                  <DATA-TYPE-MAPS>
                    <DATA-TYPE-MAP>
                      <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Types/Ratio</APPLICATION-DATA-TYPE-REF>
                      <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/TreeA/Types/Ratio</IMPLEMENTATION-DATA-TYPE-REF>
                    </DATA-TYPE-MAP>
                    <DATA-TYPE-MAP>
                      <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Types/Ratio</APPLICATION-DATA-TYPE-REF>
                      <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/TreeB/Types/Ratio</IMPLEMENTATION-DATA-TYPE-REF>
                    </DATA-TYPE-MAP>
                  </DATA-TYPE-MAPS>
                </DATA-TYPE-MAPPING-SET>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>Interfaces</SHORT-NAME>
              <ELEMENTS>
                <SENDER-RECEIVER-INTERFACE>
                  <SHORT-NAME>IRatio</SHORT-NAME>
                  <IS-SERVICE>false</IS-SERVICE>
                  <DATA-ELEMENTS>
                    <VARIABLE-DATA-PROTOTYPE>
                      <SHORT-NAME>value</SHORT-NAME>
                      <TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Acme/App/Types/Ratio</TYPE-TREF>
                    </VARIABLE-DATA-PROTOTYPE>
                  </DATA-ELEMENTS>
                </SENDER-RECEIVER-INTERFACE>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>Components</SHORT-NAME>
              <ELEMENTS>
                <APPLICATION-SW-COMPONENT-TYPE>
                  <SHORT-NAME>Sensor</SHORT-NAME>
                  <PORTS>
                    <P-PORT-PROTOTYPE>
                      <SHORT-NAME>pRatio</SHORT-NAME>
                      <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/App/Interfaces/IRatio</PROVIDED-INTERFACE-TREF>
                    </P-PORT-PROTOTYPE>
                  </PORTS>
                  <INTERNAL-BEHAVIORS>
                    <SWC-INTERNAL-BEHAVIOR>
                      <SHORT-NAME>SensorBehavior</SHORT-NAME>
                      <DATA-TYPE-MAPPING-REFS>
                        <DATA-TYPE-MAPPING-REF DEST="DATA-TYPE-MAPPING-SET">/Acme/App/Maps/Set</DATA-TYPE-MAPPING-REF>
                      </DATA-TYPE-MAPPING-REFS>
                      <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                    </SWC-INTERNAL-BEHAVIOR>
                  </INTERNAL-BEHAVIORS>
                </APPLICATION-SW-COMPONENT-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: One component declared identically in two packages (a MERGED group) with a
#: composition placing the member the merge did not keep. ``Parts`` names the
#: non-primary declaration alone; ``TreeB`` names it with the composition above it.
#: Invented names only.
SELECTION_MERGED_COMPONENT_ARXML = """<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>Common</SHORT-NAME>
          <ELEMENTS>
            <SW-BASE-TYPE>
              <SHORT-NAME>Word</SHORT-NAME>
              <CATEGORY>FIXED_LENGTH</CATEGORY>
              <BASE-TYPE-SIZE>16</BASE-TYPE-SIZE>
              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>
              <NATIVE-DECLARATION>uint16</NATIVE-DECLARATION>
            </SW-BASE-TYPE>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Level</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/Common/Word</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
            <SENDER-RECEIVER-INTERFACE>
              <SHORT-NAME>ILevel</SHORT-NAME>
              <IS-SERVICE>false</IS-SERVICE>
              <DATA-ELEMENTS>
                <VARIABLE-DATA-PROTOTYPE>
                  <SHORT-NAME>level</SHORT-NAME>
                  <TYPE-TREF DEST="IMPLEMENTATION-DATA-TYPE">/Acme/Common/Level</TYPE-TREF>
                </VARIABLE-DATA-PROTOTYPE>
              </DATA-ELEMENTS>
            </SENDER-RECEIVER-INTERFACE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>TreeA</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>Components</SHORT-NAME>
              <ELEMENTS>
                <APPLICATION-SW-COMPONENT-TYPE>
                  <SHORT-NAME>Sensor</SHORT-NAME>
                  <PORTS>
                    <P-PORT-PROTOTYPE>
                      <SHORT-NAME>pLevel</SHORT-NAME>
                      <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/Common/ILevel</PROVIDED-INTERFACE-TREF>
                    </P-PORT-PROTOTYPE>
                  </PORTS>
                  <INTERNAL-BEHAVIORS>
                    <SWC-INTERNAL-BEHAVIOR>
                      <SHORT-NAME>Sensor_InternalBehavior</SHORT-NAME>
                      <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                      <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                    </SWC-INTERNAL-BEHAVIOR>
                  </INTERNAL-BEHAVIORS>
                </APPLICATION-SW-COMPONENT-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>TreeB</SHORT-NAME>
          <AR-PACKAGES>
            <AR-PACKAGE>
              <SHORT-NAME>Parts</SHORT-NAME>
              <ELEMENTS>
                <APPLICATION-SW-COMPONENT-TYPE>
                  <SHORT-NAME>Sensor</SHORT-NAME>
                  <PORTS>
                    <P-PORT-PROTOTYPE>
                      <SHORT-NAME>pLevel</SHORT-NAME>
                      <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Acme/Common/ILevel</PROVIDED-INTERFACE-TREF>
                    </P-PORT-PROTOTYPE>
                  </PORTS>
                  <INTERNAL-BEHAVIORS>
                    <SWC-INTERNAL-BEHAVIOR>
                      <SHORT-NAME>Sensor_InternalBehavior</SHORT-NAME>
                      <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                      <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                    </SWC-INTERNAL-BEHAVIOR>
                  </INTERNAL-BEHAVIORS>
                </APPLICATION-SW-COMPONENT-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
            <AR-PACKAGE>
              <SHORT-NAME>Comps</SHORT-NAME>
              <ELEMENTS>
                <COMPOSITION-SW-COMPONENT-TYPE>
                  <SHORT-NAME>Wrap</SHORT-NAME>
                  <COMPONENTS>
                    <SW-COMPONENT-PROTOTYPE>
                      <SHORT-NAME>sensor</SHORT-NAME>
                      <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/TreeB/Parts/Sensor</TYPE-TREF>
                    </SW-COMPONENT-PROTOTYPE>
                  </COMPONENTS>
                </COMPOSITION-SW-COMPONENT-TYPE>
              </ELEMENTS>
            </AR-PACKAGE>
          </AR-PACKAGES>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""


class TestAPackagesSelectionAfterTheVerdict:
    """The verdict is taken over the whole file, the selection narrows it.

    A conflicting group of which the selection keeps exactly **one** member is
    re-admitted as that member and its conflict line suppressed; keeping **two**
    keeps the conflict. *Keeps* is read by package first, and only when the
    selection names no member is the reference graph asked which member is reached.
    A reference to the excluded member binds to nothing (the two differ) and is kept
    as unresolved, *outside the selected packages*, a cause produced here alone.
    """

    SHAPES_DIR = Path(__file__).parent / "fixtures" / "arxml_import_shapes"
    #: Two parallel trees, App typed out of TreeA alone.
    CONFLICT = SHAPES_DIR / "packages_selection_conflict.arxml"

    @staticmethod
    def _sections(rendered: str) -> dict[str, list[str]]:
        headings = ("Merged declarations", "Conflicting declarations", "Unresolved references")
        lines = rendered.split("\n")
        sections: dict[str, list[str]] = {}
        for index, line in enumerate(lines):
            for heading in headings:
                if line.startswith(heading):
                    end = lines.index("", index) if "" in lines[index:] else len(lines)
                    sections[heading] = lines[index:end]
        return sections

    def test_a_selection_keeping_one_member_of_a_conflicting_group_imports_that_member(self, tmp_path: Path) -> None:
        """`--packages App` names neither tree, so the reference graph decides which member survives."""
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)

        report = run_import(str(self.CONFLICT), str(project / "swcraft.yaml"), packages=["App"])

        assert report.conflicting_groups == []
        assert report.unresolved_references == []
        assert "Conflicting declarations" not in self._sections(report.render())
        # Suppressed is not silent: the user asked for neither declaration by name.
        assert [line for line in report.closure_lines if "re-admitted" in line] == [
            "2 conflicting name group(s) re-admitted (the selection keeps one declaration of each): "
            "base_types/SW-BASE-TYPE/Word at /Acme/TreeA/Types/Word, "
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Ratio at /Acme/TreeA/Types/Ratio"
        ]
        assert (model_element_path(model_root, "Word", kind="base_type")).is_file()
        assert (model_element_path(model_root, "Ratio", kind="value_type")).is_file()
        assert (
            yaml.safe_load((model_element_path(model_root, "Word", kind="base_type")).read_text(encoding="utf-8"))[
                "size"
            ]
            == 16
        )
        assert (
            yaml.safe_load((model_element_path(model_root, "Ratio", kind="value_type")).read_text(encoding="utf-8"))[
                "base"
            ]
            == "Word"
        )
        assert (report.imported_data_types, report.imported_interfaces, report.imported_swcs) == (2, 1, 1)

        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues

    def test_a_re_admission_the_closure_prunes_is_not_announced_as_one(self, tmp_path: Path) -> None:
        """A re-admission the closure prunes is not announced as one, and the prune has its own reason.

        Not *outside the selection*: that is false of a package the user named.
        """
        project = scaffold_import_project(tmp_path)

        report = run_import(str(self.CONFLICT), str(project / "swcraft.yaml"), packages=["App", "TreeB"])

        assert report.conflicting_groups == []
        # Suppressing a conflict line and then saying nothing would leave the clean
        # report the section exists to prevent.
        assert [line for line in report.closure_lines if "re-admitted" in line] == [
            "2 conflicting name group(s) re-admitted and then excluded (the selection keeps one "
            "declaration of each, and nothing it kept references that declaration): "
            "base_types/SW-BASE-TYPE/Word at /Acme/TreeB/Types/Word, "
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Ratio at /Acme/TreeB/Types/Ratio"
        ]
        assert [line for line in report.closure_lines if "data type(s) excluded" in line] == [
            "2 data type(s) excluded (inside the selection, but nothing the selection kept "
            "references them): Ratio, Word"
        ]
        # No data type is written, which is why the line above is the truthful one.
        assert (report.imported_data_types, report.imported_interfaces, report.imported_swcs) == (0, 1, 1)
        assert [(record.target, record.cause) for record in report.unresolved_references] == [
            ("/Acme/TreeA/Types/Ratio", CAUSE_SELECTION)
        ]
        assert not model_element_path(model_root_of(project), "Ratio", layer="implementation_types").exists()

    def test_a_declaration_outside_the_selection_keeps_the_older_sentence(self, tmp_path: Path) -> None:
        """A declaration outside the selection keeps the older sentence, so neither reason swallows the other."""
        project = scaffold_import_project(tmp_path)

        report = run_import(str(self.CONFLICT), str(project / "swcraft.yaml"), packages=["App", "TreeA"])

        assert [line for line in report.closure_lines if "re-admitted" in line] == [
            "2 conflicting name group(s) re-admitted (the selection keeps one declaration of each): "
            "base_types/SW-BASE-TYPE/Word at /Acme/TreeA/Types/Word, "
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Ratio at /Acme/TreeA/Types/Ratio"
        ]
        assert [line for line in report.closure_lines if "and then excluded" in line] == []
        assert [line for line in report.closure_lines if "nothing the selection kept" in line] == []
        assert (report.imported_data_types, report.imported_interfaces, report.imported_swcs) == (2, 1, 1)

    def test_a_selection_keeping_both_members_keeps_the_conflict(self, tmp_path: Path) -> None:
        """`--packages Acme` is both trees, so the verdict stands and the reference reads as the conflict."""
        project = scaffold_import_project(tmp_path)

        report = run_import(str(self.CONFLICT), str(project / "swcraft.yaml"), packages=["Acme"])

        assert [str(group.key) for group in report.conflicting_groups] == [
            "base_types/SW-BASE-TYPE/Word",
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Ratio",
        ]
        assert [record.cause for record in report.unresolved_references] == [CAUSE_CONFLICT]
        assert not model_element_path(model_root_of(project), "Ratio", layer="implementation_types").exists()

    def test_a_selection_excluding_a_target_names_it_outside_the_selected_packages(self, tmp_path: Path) -> None:
        """A reference to the declaration the selection excluded is kept, outside the selected packages."""
        source = tmp_path / "excluded_target.arxml"
        source.write_text(SELECTION_EXCLUDED_TARGET_ARXML, encoding="utf-8")
        project = scaffold_import_project(tmp_path)

        report = run_import(str(source), str(project / "swcraft.yaml"), packages=["App", "TreeA"])

        assert report.conflicting_groups == []
        assert [(record.target, record.cause) for record in report.unresolved_references] == [
            ("/Acme/TreeB/Types/Ratio", CAUSE_SELECTION)
        ]
        section = self._sections(report.render())["Unresolved references"]
        assert section[1] == (
            "  - /Acme/TreeB/Types/Ratio (DEST IMPLEMENTATION-DATA-TYPE) is outside the selected "
            "packages; 1 referring element(s):"
        )
        elements = yaml.safe_load((model_root_of(project) / "interfaces" / "IRatio.yaml").read_text(encoding="utf-8"))[
            "data_elements"
        ]
        assert [element["implementation_type"] for element in elements] == ["Ratio", "/Acme/TreeB/Types/Ratio"]

    def test_a_narrowed_import_reports_only_the_references_its_own_project_carries(self, tmp_path: Path) -> None:
        """An unresolved record or external stub every referrer of which the selection dropped is gone."""
        source = tmp_path / "narrowed.arxml"
        source.write_text(SELECTION_NARROWED_REPORT_ARXML, encoding="utf-8")

        whole = run_import(str(source), str(scaffold_import_project(tmp_path, "whole") / "swcraft.yaml"))
        narrowed_project = scaffold_import_project(tmp_path, "narrowed")
        narrowed = run_import(str(source), str(narrowed_project / "swcraft.yaml"), packages=["GroupA"])

        assert whole.unresolved_references == []
        assert [(stub.target, len(stub.referrers)) for stub in whole.external_type_stubs] == [
            ("/Acme/Elsewhere/LevelB", 1)
        ]
        assert narrowed.external_type_stubs == []
        assert not model_element_path(model_root_of(narrowed_project), "LevelB", layer="implementation_types").exists()
        assert narrowed.unresolved_references == []
        assert "Unresolved references" not in self._sections(narrowed.render())
        assert "UNRESOLVED " not in narrowed.render()
        result = check_cross_layer_consistency(model_root=str(model_root_of(narrowed_project)))
        assert result.consistent, result.issues

    def test_a_selection_narrows_a_conflicting_connector_group_too(self, tmp_path: Path) -> None:
        """A conflicting connector group is narrowed like every other kind that takes a verdict.

        Without connectors in ``selection_reach`` the selected connector would be
        dropped and the conflict line would disclose a filtered-out declaration.
        """
        source = tmp_path / "connector_conflict.arxml"
        source.write_text(SELECTION_CONNECTOR_CONFLICT_ARXML, encoding="utf-8")

        # Over the whole file the verdict stands: both declarations are dropped.
        whole = run_import(str(source), str(scaffold_import_project(tmp_path, "whole") / "swcraft.yaml"))
        assert [str(group.key) for group in whole.conflicting_groups] == ["connectors/ASSEMBLY-SW-CONNECTOR/Wire"]
        assert whole.imported_connectors == 0

        narrowed_project = scaffold_import_project(tmp_path, "narrowed")
        narrowed = run_import(str(source), str(narrowed_project / "swcraft.yaml"), packages=["TreeA"])

        assert narrowed.conflicting_groups == []
        assert "Conflicting declarations" not in self._sections(narrowed.render())
        assert [line for line in narrowed.closure_lines if "re-admitted" in line] == [
            "1 conflicting name group(s) re-admitted (the selection keeps one declaration of each): "
            "connectors/ASSEMBLY-SW-CONNECTOR/Wire at /Acme/TreeA/Cell/Wire"
        ]
        assert narrowed.imported_connectors == 1
        # TreeA's member: the endpoints name the prototypes of `Cell`, never `Cell2`'s.
        written = (model_root_of(narrowed_project) / "connectors" / "Wire.yaml").read_text(encoding="utf-8")
        connector = yaml.safe_load(written)
        assert connector["composition"] == "Cell"
        result = check_cross_layer_consistency(model_root=str(model_root_of(narrowed_project)))
        assert result.consistent, result.issues

    def test_a_selection_reaches_a_group_through_an_application_primitives_mapping_set(self, tmp_path: Path) -> None:
        """The closure walk follows an application primitive's ``DATA-TYPE-MAP`` entry.

        Without that edge the implementation type the mapping set pairs it with is
        dropped and ``rule:data-type.application-type-unmapped`` reports.
        """
        source = tmp_path / "mapping_set_reach.arxml"
        source.write_text(SELECTION_MAPPING_SET_REACH_ARXML, encoding="utf-8")

        # Over the whole file both groups conflict; the primitive and its interface
        # are still written, with the map spelled as the export spelled it.
        whole = run_import(str(source), str(scaffold_import_project(tmp_path, "whole") / "swcraft.yaml"))
        assert [str(group.key) for group in whole.conflicting_groups] == [
            "base_types/SW-BASE-TYPE/Word",
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Raw",
        ]
        assert (whole.imported_data_types, whole.imported_interfaces) == (1, 1)
        assert [(record.target, record.cause) for record in whole.unresolved_references] == [
            ("/Acme/Left/Raw", CAUSE_CONFLICT)
        ]

        narrowed_project = scaffold_import_project(tmp_path, "narrowed")
        narrowed = run_import(str(source), str(narrowed_project / "swcraft.yaml"), packages=["App"])

        # The entry names Left's declaration, so Left's is the member each group
        # keeps, and the walk carries on to the base type under it.
        assert narrowed.conflicting_groups == []
        assert [line for line in narrowed.closure_lines if "re-admitted" in line] == [
            "2 conflicting name group(s) re-admitted (the selection keeps one declaration of each): "
            "base_types/SW-BASE-TYPE/Word at /Acme/Left/Word, "
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Raw at /Acme/Left/Raw"
        ]
        assert (narrowed.imported_data_types, narrowed.imported_interfaces) == (3, 1)
        model_root = model_root_of(narrowed_project)
        sensor = yaml.safe_load((model_root / "swc" / "App" / "Sensor.yaml").read_text(encoding="utf-8"))
        assert [port["interface"] for port in sensor["ports"]] == ["ISpeed"]
        # The chain the entry names is in the project: the physical view, its
        # implementation type and that type's base type.
        speed = yaml.safe_load(
            (model_element_path(model_root, "Speed", kind="application_type")).read_text(encoding="utf-8")
        )
        raw = yaml.safe_load((model_element_path(model_root, "Raw", kind="value_type")).read_text(encoding="utf-8"))
        assert speed["kind"] == "application_type"
        assert (raw["kind"], raw["base"]) == ("value_type", "Word")

    def test_a_selection_reaches_the_target_the_mapping_layer_falls_back_to(self, tmp_path: Path) -> None:
        """The walk reaches the generic entry the mapping layer falls back to when the twin is excluded.

        The twin branch requires ``registry.resolve(twin) is not None``, decided after
        ``narrow_to_selection``, so an excluded twin falls through to the generic entry.
        Without this edge the **singleton** primitive (which takes no verdict) would be
        skipped with its interface and port.
        """
        source = tmp_path / "mapping_set_fall_back.arxml"
        source.write_text(SELECTION_MAPPING_SET_FALL_BACK_ARXML, encoding="utf-8")

        # Over the whole file both groups conflict.
        whole = run_import(str(source), str(scaffold_import_project(tmp_path, "whole") / "swcraft.yaml"))
        assert [str(group.key) for group in whole.conflicting_groups] == [
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Raw",
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Speed",
        ]

        narrowed_project = scaffold_import_project(tmp_path, "narrowed")
        narrowed = run_import(str(source), str(narrowed_project / "swcraft.yaml"), packages=["App", "TreeA"])

        assert narrowed.conflicting_groups == []
        # Both groups are re-admitted. The excluded twin's own group is pruned:
        # the primitive falls through to the GENERIC entry, so nothing kept
        # references that declaration.
        assert [line for line in narrowed.closure_lines if "re-admitted" in line] == [
            "1 conflicting name group(s) re-admitted (the selection keeps one declaration of each): "
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Raw at /Acme/GenLeft/Raw",
            "1 conflicting name group(s) re-admitted and then excluded (the selection keeps one "
            "declaration of each, and nothing it kept references that declaration): "
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Speed at /Acme/TreeA/Speed",
        ]
        assert (narrowed.imported_data_types, narrowed.imported_interfaces) == (3, 1)
        model_root = model_root_of(narrowed_project)
        sensor = yaml.safe_load((model_root / "swc" / "App" / "Sensor.yaml").read_text(encoding="utf-8"))
        assert [port["interface"] for port in sensor["ports"]] == ["ISpeed"]
        # The re-admitted target is in the project over its own base type; the
        # primitive is written under its declared name (another name space than
        # the excluded twin's `Speed`).
        primitive = yaml.safe_load(
            (model_element_path(model_root, "Speed", kind="application_type")).read_text(encoding="utf-8")
        )
        assert not model_element_path(model_root, "Speed", kind="value_type").exists()
        raw = yaml.safe_load((model_element_path(model_root, "Raw", kind="value_type")).read_text(encoding="utf-8"))
        assert primitive["kind"] == "application_type"
        assert (raw["kind"], raw["base"]) == ("value_type", "Octet")

    def test_a_fall_back_inside_the_twins_own_group_is_not_walked_a_second_time(self, tmp_path: Path) -> None:
        """A fall-back inside the twin's own group is not walked a second time.

        Reaching both members would leave the group conflicting and drop the
        primitive, its interface and port; whichever member the group is narrowed to,
        the layer resolves it. Fails if the walk follows both candidates unconditionally.
        """
        source = tmp_path / "mapping_set_one_group.arxml"
        source.write_text(SELECTION_MAPPING_SET_FALL_BACK_IN_ONE_GROUP_ARXML, encoding="utf-8")

        whole = run_import(str(source), str(scaffold_import_project(tmp_path, "whole") / "swcraft.yaml"))
        assert [str(group.key) for group in whole.conflicting_groups] == [
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Speed"
        ]

        narrowed_project = scaffold_import_project(tmp_path, "narrowed")
        narrowed = run_import(str(source), str(narrowed_project / "swcraft.yaml"), packages=["App"])

        # The twin entry is the last one, so it names TreeB's declaration.
        assert narrowed.conflicting_groups == []
        assert [line for line in narrowed.closure_lines if "re-admitted" in line] == [
            "1 conflicting name group(s) re-admitted (the selection keeps one declaration of each): "
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Speed at /Acme/TreeB/Speed"
        ]
        assert (narrowed.imported_data_types, narrowed.imported_interfaces, narrowed.imported_swcs) == (2, 1, 1)
        model_root = model_root_of(narrowed_project)
        # The primitive collapsed onto its twin: one element, no `_app` name.
        speed = yaml.safe_load((model_element_path(model_root, "Speed", kind="value_type")).read_text(encoding="utf-8"))
        assert (speed["kind"], speed["base"]) == ("value_type", "WordB")
        assert not model_element_path(model_root, "Speed_app", layer="implementation_types").exists()
        interface = yaml.safe_load((model_root / "interfaces" / "ISpeed.yaml").read_text(encoding="utf-8"))
        assert [element["implementation_type"] for element in interface["data_elements"]] == ["Speed"]
        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues

    @pytest.mark.parametrize(
        ("packages", "member", "base_size"),
        [
            pytest.param(["App"], "/Acme/TreeB/Speed", 32, id="reached-chooses-the-twin"),
            pytest.param(["App", "TreeA"], "/Acme/TreeA/Speed", 8, id="the-packages-choose-the-fall-back"),
        ],
    )
    def test_the_one_group_exception_follows_the_selections_own_precedence(
        self, tmp_path: Path, packages: list[str], member: str, base_size: int
    ) -> None:
        """The walk's one exception follows ``narrow_to_selection``'s precedence: *selected* first, then *reached*.

        ``--packages App`` names neither member, so the walk narrows to the twin;
        ``--packages App,TreeA`` names one, and that member's base must be walked, or
        its base is left an unresolved ``outside-selection`` reference ``check-model``
        refuses. The second case fails for a walk that reads *reached* alone.
        """
        source = tmp_path / "mapping_set_one_group_one_base_group.arxml"
        source.write_text(SELECTION_MAPPING_SET_ONE_GROUP_OVER_ONE_BASE_GROUP_ARXML, encoding="utf-8")

        # Over the whole file both groups conflict: the base types by size, the
        # implementation types by the verdict's edge inheritance.
        whole = run_import(str(source), str(scaffold_import_project(tmp_path, "whole") / "swcraft.yaml"))
        assert [str(group.key) for group in whole.conflicting_groups] == [
            "base_types/SW-BASE-TYPE/Word",
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Speed",
        ]

        narrowed_project = scaffold_import_project(tmp_path, "narrowed")
        narrowed = run_import(str(source), str(narrowed_project / "swcraft.yaml"), packages=packages)

        assert narrowed.conflicting_groups == []
        assert narrowed.unresolved_references == []
        base = "/Acme/BaseA/Word" if base_size == 8 else "/Acme/BaseB/Word"
        assert [line for line in narrowed.closure_lines if "re-admitted" in line] == [
            "2 conflicting name group(s) re-admitted (the selection keeps one declaration of each): "
            f"base_types/SW-BASE-TYPE/Word at {base}, implementation_types/IMPLEMENTATION-DATA-TYPE/Speed at {member}"
        ]
        model_root = model_root_of(narrowed_project)
        # The value type rests on the kept base type by NAME, not on an
        # undeclared ARXML path.
        speed = yaml.safe_load((model_element_path(model_root, "Speed", kind="value_type")).read_text(encoding="utf-8"))
        word = yaml.safe_load((model_element_path(model_root, "Word", kind="base_type")).read_text(encoding="utf-8"))
        assert (speed["kind"], speed["base"]) == ("value_type", "Word")
        assert (word["kind"], word["size"]) == ("base_type", base_size)
        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues

    def test_a_merged_one_group_pair_the_packages_name_both_of_still_re_admits_below_it(self, tmp_path: Path) -> None:
        """A **merged** one-group pair both members of which are selected still re-admits what it rests on.

        The verdict's edge inheritance does not reach past the **singleton** below it, so without
        the edge the conflicting group further down stays conflicting, ``check-model``
        refuses the project and the conflict line names an excluded package.
        """
        source = tmp_path / "merged_one_group_over_a_singleton.arxml"
        source.write_text(SELECTION_MERGED_ONE_GROUP_OVER_A_SINGLETON_ARXML, encoding="utf-8")

        # Over the whole file the Speed group conflicts: the merged Word group
        # keeps its verdict across the singleton between them.
        whole = run_import(str(source), str(scaffold_import_project(tmp_path, "whole") / "swcraft.yaml"))
        assert [str(group.key) for group in whole.merged_groups] == [
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Word"
        ]
        assert [str(group.key) for group in whole.conflicting_groups] == [
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Speed"
        ]

        narrowed_project = scaffold_import_project(tmp_path, "narrowed")
        narrowed = run_import(str(source), str(narrowed_project / "swcraft.yaml"), packages=["Selected"])

        assert narrowed.conflicting_groups == []
        assert narrowed.unresolved_references == []
        assert [line for line in narrowed.closure_lines if "re-admitted" in line] == [
            "1 conflicting name group(s) re-admitted (the selection keeps one declaration of each): "
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Speed at /Acme/TreeX/Types/Speed"
        ]
        model_root = model_root_of(narrowed_project)
        # The primary's chain resolves by NAME the whole way down.
        level = yaml.safe_load(
            (model_element_path(model_root, "Level", kind="reference_type")).read_text(encoding="utf-8")
        )
        speed = yaml.safe_load((model_element_path(model_root, "Speed", kind="value_type")).read_text(encoding="utf-8"))
        assert (level["kind"], level["base"]) == ("reference_type", "Speed")
        assert (speed["kind"], speed["base"]) == ("value_type", "Uint16")
        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues

    @pytest.mark.parametrize(
        "packages",
        [
            pytest.param(["App"], id="reached-chooses-the-member"),
            pytest.param(["App", "TreeA"], id="the-packages-choose-the-member"),
        ],
    )
    def test_a_one_group_row_is_narrowed_to_the_member_that_can_register(
        self, tmp_path: Path, packages: list[str]
    ) -> None:
        """Where the walk alone narrows a conflicting one-group row, it declares the member that can register.

        Declaring the twin that registers nothing would exclude the generic entry and
        skip the primitive, its interface and port while the report announced a
        re-admission (and ``check-model`` stays green). ``App TreeA`` takes the choice
        away from the walk; one assertion holds both parameters.
        """
        source = tmp_path / "one_group_whose_twin_cannot_register.arxml"
        source.write_text(SELECTION_ONE_GROUP_WHOSE_TWIN_CANNOT_REGISTER_ARXML, encoding="utf-8")

        # Over the whole file the group conflicts and nothing narrows it.
        whole = run_import(str(source), str(scaffold_import_project(tmp_path, "whole") / "swcraft.yaml"))
        assert [str(group.key) for group in whole.conflicting_groups] == [
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Ratio"
        ]

        narrowed_project = scaffold_import_project(tmp_path, "narrowed")
        narrowed = run_import(str(source), str(narrowed_project / "swcraft.yaml"), packages=packages)

        assert narrowed.conflicting_groups == []
        assert narrowed.unresolved_references == []
        # The member re-admitted is the one that produces an element.
        assert [line for line in narrowed.closure_lines if "re-admitted" in line] == [
            "1 conflicting name group(s) re-admitted (the selection keeps one declaration of each): "
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Ratio at /Acme/TreeA/Types/Ratio"
        ]
        assert (narrowed.imported_data_types, narrowed.imported_interfaces, narrowed.imported_swcs) == (3, 1, 1)
        model_root = model_root_of(narrowed_project)
        ratio = yaml.safe_load((model_element_path(model_root, "Ratio", kind="value_type")).read_text(encoding="utf-8"))
        assert (ratio["kind"], ratio["base"]) == ("value_type", "Uint16")
        sensor = yaml.safe_load((model_root / "swc" / "Components" / "Sensor.yaml").read_text(encoding="utf-8"))
        assert [(port["name"], port["interface"]) for port in sensor["ports"]] == [("pRatio", "IRatio")]
        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues

    def test_a_selection_naming_a_merged_groups_other_declaration_keeps_the_element(self, tmp_path: Path) -> None:
        """A merged group is one element every member path resolves to, for the selection as well.

        A lookup by the selected declaration's own path alone would refuse a selection
        of the non-primary package and prune the component out of a wider one.
        """
        source = tmp_path / "merged_component.arxml"
        source.write_text(SELECTION_MERGED_COMPONENT_ARXML, encoding="utf-8")

        # The package holding the non-primary declaration ALONE: one component,
        # its interface and the two types under it, and no refusal.
        parts_project = scaffold_import_project(tmp_path, "parts")
        parts = run_import(str(source), str(parts_project / "swcraft.yaml"), packages=["Parts"])

        assert [str(group.key) for group in parts.merged_groups] == ["swc/APPLICATION-SW-COMPONENT-TYPE/Sensor"]
        assert (parts.imported_swcs, parts.imported_interfaces, parts.imported_data_types) == (1, 1, 2)
        # The merged element is written in the PRIMARY declaration's package
        # directory: one element every member path resolves to.
        assert (model_root_of(parts_project) / "swc" / "Components" / "Sensor.yaml").exists()

        # ...and the package holding it together with the composition that places
        # it keeps the member.
        wrap_project = scaffold_import_project(tmp_path, "wrap")
        wrap = run_import(str(source), str(wrap_project / "swcraft.yaml"), packages=["TreeB"])

        assert wrap.imported_swcs == 1
        composition = yaml.safe_load(
            (model_root_of(wrap_project) / "compositions" / "Wrap.yaml").read_text(encoding="utf-8")
        )
        assert [(member["name"], member["type"]) for member in composition["members"]] == [("sensor", "Sensor")]
        result = check_cross_layer_consistency(model_root=str(model_root_of(wrap_project)))
        assert result.consistent, result.issues


class TestNoAlternativeAnswerForTheWalkKeepsStrictlyMore:
    """A **bounded differential** over ``merge._walked_chain``'s one answer.

    Each corpus shape is imported under each selection once per candidate answer
    (twin, fallback, both, neither, the group's primary, the product's), and no
    alternative may keep strictly more: both its sets -- in-selection declarations
    skipped, and ``(target, cause)`` of the unresolved records -- are subsets of the
    product's, one properly. *Kept more* is not *wrote more*: a twin collapse writes
    one element where a generic step writes two.

    The corpus: generic entry on the twin's group or another; twin's and fallback's
    base type with or without ``BASE-TYPE-SIZE``; four selections. Each candidate
    rests on its own declaration of one base-type ``SHORT-NAME``.

    Does not reach:

    * the **merged** one-group row over a singleton (no choice is observable without
      a third level; the merged one-group test above pins it);
    * every ``selection_reach`` edge but the ``DATA-TYPE-MAP`` one;
    * compositions, connectors and requirements;
    * a loss every candidate suffers alike: the oracle is domination, not correctness.
    """

    #: The rows where an alternative keeps strictly more, a decision rather than a
    #: defect: the two-group row's over-reach. The walk declares **both**
    #: candidates (telling which branch the mapping layer takes needs the twin's
    #: narrowing, the cycle ``reachable_mapping_targets`` refuses), so a third group
    #: both land in stays conflicting.
    #:
    #: Asserted as a SET both ways: a new dominated row fails, and so does one of
    #: these ceasing to be dominated.
    KNOWN_DOMINATED = {
        "two-groups/twin-registers/fallback-registers/App",
        "two-groups/twin-registers/fallback-refused/App",
    }

    ANSWERS = ("actual", "twin", "fallback", "both", "neither", "primary")

    @staticmethod
    def _shape(*, same_name: bool, twin_registers: bool, fallback_registers: bool) -> str:
        """One corpus row as ARXML. Invented names only.

        The mapping set names the fallback first (the generic entry ``setdefault``
        keeps) and the twin last (which plain assignment keeps).
        """

        def base(size: int | None) -> str:
            size_line = f"              <BASE-TYPE-SIZE>{size}</BASE-TYPE-SIZE>\n" if size else ""
            return (
                "            <SW-BASE-TYPE>\n"
                "              <SHORT-NAME>Word</SHORT-NAME>\n"
                "              <CATEGORY>FIXED_LENGTH</CATEGORY>\n"
                f"{size_line}"
                "              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>\n"
                "              <NATIVE-DECLARATION>uint16</NATIVE-DECLARATION>\n"
                "            </SW-BASE-TYPE>\n"
            )

        def impl(name: str, tree: str) -> str:
            return (
                "            <IMPLEMENTATION-DATA-TYPE>\n"
                f"              <SHORT-NAME>{name}</SHORT-NAME>\n"
                "              <CATEGORY>VALUE</CATEGORY>\n"
                "              <SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS>\n"
                "              <SW-DATA-DEF-PROPS-CONDITIONAL>\n"
                f'                <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/{tree}/Types/Word</BASE-TYPE-REF>\n'
                "              </SW-DATA-DEF-PROPS-CONDITIONAL>\n"
                "              </SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>\n"
                "            </IMPLEMENTATION-DATA-TYPE>\n"
            )

        fallback_name = "Ratio" if same_name else "Other"
        twin_tree = (
            "        <AR-PACKAGE>\n"
            "          <SHORT-NAME>TreeT</SHORT-NAME>\n"
            "          <AR-PACKAGES><AR-PACKAGE><SHORT-NAME>Types</SHORT-NAME>\n"
            "          <ELEMENTS>\n"
            f"{base(16 if twin_registers else None)}{impl('Ratio', 'TreeT')}"
            "          </ELEMENTS>\n"
            "          </AR-PACKAGE></AR-PACKAGES>\n"
            "        </AR-PACKAGE>\n"
        )
        fallback_tree = (
            "        <AR-PACKAGE>\n"
            "          <SHORT-NAME>TreeF</SHORT-NAME>\n"
            "          <AR-PACKAGES><AR-PACKAGE><SHORT-NAME>Types</SHORT-NAME>\n"
            "          <ELEMENTS>\n"
            f"{base(32 if fallback_registers else None)}{impl(fallback_name, 'TreeF')}"
            "          </ELEMENTS>\n"
            "          </AR-PACKAGE></AR-PACKAGES>\n"
            "        </AR-PACKAGE>\n"
        )
        return (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<AUTOSAR xmlns="http://autosar.org/schema/r4.0" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">\n'
            "  <AR-PACKAGES>\n"
            "    <AR-PACKAGE>\n"
            "      <SHORT-NAME>Acme</SHORT-NAME>\n"
            "      <AR-PACKAGES>\n"
            f"{twin_tree}{fallback_tree}"
            "        <AR-PACKAGE>\n"
            "          <SHORT-NAME>App</SHORT-NAME>\n"
            "          <AR-PACKAGES>\n"
            "            <AR-PACKAGE><SHORT-NAME>Types</SHORT-NAME><ELEMENTS>\n"
            "              <APPLICATION-PRIMITIVE-DATA-TYPE>\n"
            "                <SHORT-NAME>Ratio</SHORT-NAME><CATEGORY>VALUE</CATEGORY>\n"
            "              </APPLICATION-PRIMITIVE-DATA-TYPE>\n"
            "            </ELEMENTS></AR-PACKAGE>\n"
            "            <AR-PACKAGE><SHORT-NAME>Maps</SHORT-NAME><ELEMENTS>\n"
            "              <DATA-TYPE-MAPPING-SET><SHORT-NAME>Set</SHORT-NAME><DATA-TYPE-MAPS>\n"
            "                <DATA-TYPE-MAP>\n"
            '                  <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">'
            "/Acme/App/Types/Ratio</APPLICATION-DATA-TYPE-REF>\n"
            '                  <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">'
            f"/Acme/TreeF/Types/{fallback_name}</IMPLEMENTATION-DATA-TYPE-REF>\n"
            "                </DATA-TYPE-MAP>\n"
            "                <DATA-TYPE-MAP>\n"
            '                  <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">'
            "/Acme/App/Types/Ratio</APPLICATION-DATA-TYPE-REF>\n"
            '                  <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">'
            "/Acme/TreeT/Types/Ratio</IMPLEMENTATION-DATA-TYPE-REF>\n"
            "                </DATA-TYPE-MAP>\n"
            "              </DATA-TYPE-MAPS></DATA-TYPE-MAPPING-SET>\n"
            "            </ELEMENTS></AR-PACKAGE>\n"
            "            <AR-PACKAGE><SHORT-NAME>Interfaces</SHORT-NAME><ELEMENTS>\n"
            "              <SENDER-RECEIVER-INTERFACE><SHORT-NAME>IRatio</SHORT-NAME>\n"
            "                <IS-SERVICE>false</IS-SERVICE>\n"
            "                <DATA-ELEMENTS><VARIABLE-DATA-PROTOTYPE><SHORT-NAME>value</SHORT-NAME>\n"
            '                  <TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">'
            "/Acme/App/Types/Ratio</TYPE-TREF>\n"
            "                </VARIABLE-DATA-PROTOTYPE></DATA-ELEMENTS>\n"
            "              </SENDER-RECEIVER-INTERFACE>\n"
            "            </ELEMENTS></AR-PACKAGE>\n"
            "            <AR-PACKAGE><SHORT-NAME>Components</SHORT-NAME><ELEMENTS>\n"
            "              <APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>Sensor</SHORT-NAME><PORTS>\n"
            "                <P-PORT-PROTOTYPE><SHORT-NAME>pRatio</SHORT-NAME>\n"
            '                  <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">'
            "/Acme/App/Interfaces/IRatio</PROVIDED-INTERFACE-TREF>\n"
            "                </P-PORT-PROTOTYPE>\n"
            "              </PORTS></APPLICATION-SW-COMPONENT-TYPE>\n"
            "            </ELEMENTS></AR-PACKAGE>\n"
            "          </AR-PACKAGES>\n"
            "        </AR-PACKAGE>\n"
            "      </AR-PACKAGES>\n"
            "    </AR-PACKAGE>\n"
            "  </AR-PACKAGES>\n"
            "</AUTOSAR>\n"
        )

    @staticmethod
    def _answer(kind: str, real):
        """One candidate answer, in ``merge._walked_chain``'s own signature."""

        def walked(walk, twin, fallback, *, certain):
            if kind == "actual":
                return real(walk, twin, fallback, certain=certain)
            if kind == "twin":
                return (twin,)
            if kind == "fallback":
                return (fallback,)
            if kind == "both":
                return (twin, fallback)
            if kind == "neither":
                return ()
            group = walk.decisions.group_of(twin) if twin is not None else None
            return (group.primary,) if group is not None else (twin,)

        return walked

    def test_no_alternative_answer_keeps_strictly_more_than_the_one_the_walk_gives(
        self, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No alternative dominates the walk's answer, but for the two rows it is allowed to lose."""
        from swcraft_tools.arxml_import import merge as merge_module
        from swcraft_tools.arxml_import.report import in_selected_package

        real = merge_module._walked_chain
        root = tmp_path_factory.mktemp("walk-differential")
        manifest = str(scaffold_import_project(root, "project") / "swcraft.yaml")
        source = root / "shape.arxml"
        selections = (("App",), ("App", "TreeT"), ("App", "TreeF"), ("App", "TreeT", "TreeF"))

        dominated: dict[str, list[str]] = {}
        answers_that_differ = 0
        for same_name, twin_registers, fallback_registers in itertools.product((True, False), repeat=3):
            source.write_text(
                self._shape(
                    same_name=same_name,
                    twin_registers=twin_registers,
                    fallback_registers=fallback_registers,
                ),
                encoding="utf-8",
            )
            for packages in selections:
                losses: dict[str, tuple[frozenset[str], frozenset[tuple[str, str]]]] = {}
                for kind in self.ANSWERS:
                    monkeypatch.setattr(merge_module, "_walked_chain", self._answer(kind, real))
                    report = run_import(str(source), manifest, packages=list(packages), dry_run=True)
                    # A descriptive (``report``) entry documents an element the import
                    # keeps or collapses, so it is no skipped declaration.
                    losses[kind] = (
                        frozenset(
                            entry.path
                            for entry in report.skip_entries
                            if entry.effect == "abort" and in_selected_package(entry.path, set(packages))
                        ),
                        frozenset((record.target, record.cause) for record in report.unresolved_references),
                    )
                monkeypatch.setattr(merge_module, "_walked_chain", real)

                actual = losses["actual"]
                row = "/".join(
                    (
                        "one-group" if same_name else "two-groups",
                        "twin-registers" if twin_registers else "twin-refused",
                        "fallback-registers" if fallback_registers else "fallback-refused",
                        "+".join(packages),
                    )
                )
                better = [
                    kind
                    for kind in self.ANSWERS[1:]
                    if losses[kind][0] <= actual[0]
                    and losses[kind][1] <= actual[1]
                    and (losses[kind][0] < actual[0] or losses[kind][1] < actual[1])
                ]
                if better:
                    dominated[row] = better
                answers_that_differ += len({losses[kind] for kind in self.ANSWERS[1:]}) - 1

        # The seam is live: a green run is a measurement, not a monkeypatch that
        # missed its target.
        assert answers_that_differ > 0
        assert set(dominated) == self.KNOWN_DOMINATED, dominated


class TestNoAlternativeAnswerForTheMappingSetWalkKeepsStrictlyMore:
    """The **second** bounded differential, over the mapping set's answers in the ``--packages`` walk.

    It measures the mapping set element, for which ``report._mapping_set_targets``
    declares no outgoing edge. Method and domination relation are the first
    differential's; the candidates are ``(pair answer, set answer)``: the pair's
    twin, nothing, or the product's; the set's nothing, both sides of every map,
    or either side alone.

    The corpus: the same-name pair collapsed (bare ``Ratio``) or kept (with a
    ``UNIT-REF``); its two declarations merged or conflicting; the set's second map
    inside or outside the selected package; four selections. Each row is a
    ``--dry-run``.

    Does not vary:

    * the number of sets (one per row; ``test_arxml_import_mapping_sets.py`` holds more);
    * the kinds a map may name (no ``STRUCTURE``/``ARRAY`` target, no application ``enum``);
    * the verdict on the set itself (``differing_mapping_sets.arxml``'s shape);
    * compositions, connectors, requirements and interfaces beyond the one;
    * the order of a set's maps;
    * a loss every candidate suffers alike: the oracle is domination, not correctness.
    """

    #: The rows where an alternative keeps strictly more, a decision rather than a
    #: defect: the first differential's over-reach one level out. Two edges' targets
    #: rest on one base-type ``SHORT-NAME``, so that group stays conflicting.
    #: Declaring the pair's twin alone keeps one record fewer here but loses one on
    #: the ``physics/*/inside/App`` rows, so neither dominates and the answer that
    #: re-admits more stands (the fail-closed direction).
    #:
    #: Asserted as a SET both ways: a new dominated row fails, and so does one of
    #: these ceasing to be dominated.
    KNOWN_DOMINATED = {
        "bare/identical/outside/App",
        "bare/differing/outside/App",
    }

    PAIR_ANSWERS = ("actual", "twin", "neither")
    SET_ANSWERS = ("actual", "both-sides", "application", "implementation")

    #: On how many of the 32 rows each seam is **live** (some alternative produces a
    #: different loss set), measured on this tree and moved by the corpus; `>=`
    #: because live on more rows is no regression, and needed because the aggregate
    #: assertions are satisfied by a seam live on ONE row. Does not establish: that
    #: the set seam is exercised across the axes -- it is live on exactly one row
    #: (only where a map's two sides are narrowed apart).
    MINIMUM_LIVE_PAIR_ROWS = 6
    MINIMUM_LIVE_SET_ROWS = 1

    @staticmethod
    def _shape(*, bare: bool, identical: bool, inside: bool) -> str:
        """One corpus row as ARXML. Invented names only.

        ``/Acme/Alt`` holds ``Ratio``'s second declaration, ``/Acme/TreeT`` the
        implementation twin and the unit, ``/Acme/TreeF`` the outside target of the
        second map; each tree declares its own ``Word``, so narrowing is visible.
        """

        def base(package: str, size: int) -> str:
            return (
                "            <SW-BASE-TYPE>\n"
                "              <SHORT-NAME>Word</SHORT-NAME>\n"
                "              <CATEGORY>FIXED_LENGTH</CATEGORY>\n"
                f"              <BASE-TYPE-SIZE>{size}</BASE-TYPE-SIZE>\n"
                "              <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>\n"
                "              <NATIVE-DECLARATION>uint16</NATIVE-DECLARATION>\n"
                "            </SW-BASE-TYPE>\n"
            ).replace("PACKAGE", package)

        def impl(name: str, tree: str) -> str:
            return (
                "            <IMPLEMENTATION-DATA-TYPE>\n"
                f"              <SHORT-NAME>{name}</SHORT-NAME>\n"
                "              <CATEGORY>VALUE</CATEGORY>\n"
                "              <SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS>\n"
                "              <SW-DATA-DEF-PROPS-CONDITIONAL>\n"
                f'                <BASE-TYPE-REF DEST="SW-BASE-TYPE">{tree}/Word</BASE-TYPE-REF>\n'
                "              </SW-DATA-DEF-PROPS-CONDITIONAL>\n"
                "              </SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>\n"
                "            </IMPLEMENTATION-DATA-TYPE>\n"
            )

        def unit(name: str, display: str) -> str:
            return (
                "            <UNIT>\n"
                f"              <SHORT-NAME>{name}</SHORT-NAME>\n"
                f"              <DISPLAY-NAME>{display}</DISPLAY-NAME>\n"
                "            </UNIT>\n"
            )

        def primitive(name: str, unit_ref: str | None) -> str:
            props = (
                ""
                if unit_ref is None
                else (
                    "                <SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS>\n"
                    "                <SW-DATA-DEF-PROPS-CONDITIONAL>\n"
                    f'                  <UNIT-REF DEST="UNIT">{unit_ref}</UNIT-REF>\n'
                    "                </SW-DATA-DEF-PROPS-CONDITIONAL>\n"
                    "                </SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>\n"
                )
            )
            return (
                "              <APPLICATION-PRIMITIVE-DATA-TYPE>\n"
                f"                <SHORT-NAME>{name}</SHORT-NAME><CATEGORY>VALUE</CATEGORY>\n"
                f"{props}"
                "              </APPLICATION-PRIMITIVE-DATA-TYPE>\n"
            )

        def data_type_map(application: str, implementation: str) -> str:
            return (
                "                <DATA-TYPE-MAP>\n"
                '                  <APPLICATION-DATA-TYPE-REF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">'
                f"{application}</APPLICATION-DATA-TYPE-REF>\n"
                '                  <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE">'
                f"{implementation}</IMPLEMENTATION-DATA-TYPE-REF>\n"
                "                </DATA-TYPE-MAP>\n"
            )

        # Axis 1: bare collapses onto the twin; a UNIT-REF keeps both elements.
        own_unit = None if bare else "/Acme/TreeT/Types/Scale"
        # Axis 2: how the SECOND declaration differs follows axis 1, because the
        # property that is visible differs with it.
        if identical:
            alt_unit = own_unit
            alt_map = "/Acme/TreeT/Types/Ratio"
        elif bare:
            alt_unit = None
            alt_map = "/Acme/TreeF/Types/RawGauge"
        else:
            alt_unit = "/Acme/TreeF/Types/Scale"
            alt_map = "/Acme/TreeT/Types/Ratio"
        # Axis 3: the second map's target, inside the selected package or not.
        gauge_target = "/Acme/App/Types/RawGauge" if inside else "/Acme/TreeF/Types/RawGauge"

        twin_tree = (
            "        <AR-PACKAGE>\n"
            "          <SHORT-NAME>TreeT</SHORT-NAME>\n"
            "          <AR-PACKAGES><AR-PACKAGE><SHORT-NAME>Types</SHORT-NAME>\n"
            "          <ELEMENTS>\n"
            f"{base('TreeT', 16)}{impl('Ratio', '/Acme/TreeT/Types')}{unit('Scale', 'pct')}"
            "          </ELEMENTS>\n"
            "          </AR-PACKAGE></AR-PACKAGES>\n"
            "        </AR-PACKAGE>\n"
        )
        other_tree = (
            "        <AR-PACKAGE>\n"
            "          <SHORT-NAME>TreeF</SHORT-NAME>\n"
            "          <AR-PACKAGES><AR-PACKAGE><SHORT-NAME>Types</SHORT-NAME>\n"
            "          <ELEMENTS>\n"
            f"{base('TreeF', 32)}{impl('RawGauge', '/Acme/TreeF/Types')}{unit('Scale', 'permille')}"
            "          </ELEMENTS>\n"
            "          </AR-PACKAGE></AR-PACKAGES>\n"
            "        </AR-PACKAGE>\n"
        )
        alt_tree = (
            "        <AR-PACKAGE>\n"
            "          <SHORT-NAME>Alt</SHORT-NAME>\n"
            "          <AR-PACKAGES><AR-PACKAGE><SHORT-NAME>Types</SHORT-NAME><ELEMENTS>\n"
            f"{primitive('Ratio', alt_unit)}"
            "          </ELEMENTS></AR-PACKAGE></AR-PACKAGES>\n"
            "        </AR-PACKAGE>\n"
        )
        app_types = (
            "            <AR-PACKAGE><SHORT-NAME>Types</SHORT-NAME><ELEMENTS>\n"
            f"{primitive('Ratio', own_unit)}{primitive('Gauge', None)}"
            "              <IMPLEMENTATION-DATA-TYPE>\n"
            "                <SHORT-NAME>RawGauge</SHORT-NAME>\n"
            "                <CATEGORY>VALUE</CATEGORY>\n"
            "                <SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS>\n"
            "                <SW-DATA-DEF-PROPS-CONDITIONAL>\n"
            '                  <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Acme/App/Types/Byte</BASE-TYPE-REF>\n'
            "                </SW-DATA-DEF-PROPS-CONDITIONAL>\n"
            "                </SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>\n"
            "              </IMPLEMENTATION-DATA-TYPE>\n"
            "              <SW-BASE-TYPE>\n"
            "                <SHORT-NAME>Byte</SHORT-NAME>\n"
            "                <CATEGORY>FIXED_LENGTH</CATEGORY>\n"
            "                <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>\n"
            "                <BASE-TYPE-ENCODING>NONE</BASE-TYPE-ENCODING>\n"
            "                <NATIVE-DECLARATION>uint8</NATIVE-DECLARATION>\n"
            "              </SW-BASE-TYPE>\n"
            "            </ELEMENTS></AR-PACKAGE>\n"
        )
        return (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<AUTOSAR xmlns="http://autosar.org/schema/r4.0" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">\n'
            "  <AR-PACKAGES>\n"
            "    <AR-PACKAGE>\n"
            "      <SHORT-NAME>Acme</SHORT-NAME>\n"
            "      <AR-PACKAGES>\n"
            f"{twin_tree}{other_tree}{alt_tree}"
            "        <AR-PACKAGE>\n"
            "          <SHORT-NAME>App</SHORT-NAME>\n"
            "          <AR-PACKAGES>\n"
            f"{app_types}"
            "            <AR-PACKAGE><SHORT-NAME>Maps</SHORT-NAME><ELEMENTS>\n"
            "              <DATA-TYPE-MAPPING-SET><SHORT-NAME>Set</SHORT-NAME><DATA-TYPE-MAPS>\n"
            f"{data_type_map('/Acme/App/Types/Ratio', '/Acme/TreeT/Types/Ratio')}"
            f"{data_type_map('/Acme/App/Types/Gauge', gauge_target)}"
            f"{data_type_map('/Acme/Alt/Types/Ratio', alt_map)}"
            "              </DATA-TYPE-MAPS></DATA-TYPE-MAPPING-SET>\n"
            "            </ELEMENTS></AR-PACKAGE>\n"
            "            <AR-PACKAGE><SHORT-NAME>Interfaces</SHORT-NAME><ELEMENTS>\n"
            "              <SENDER-RECEIVER-INTERFACE><SHORT-NAME>IRatio</SHORT-NAME>\n"
            "                <IS-SERVICE>false</IS-SERVICE>\n"
            "                <DATA-ELEMENTS><VARIABLE-DATA-PROTOTYPE><SHORT-NAME>value</SHORT-NAME>\n"
            '                  <TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">'
            "/Acme/App/Types/Ratio</TYPE-TREF>\n"
            "                </VARIABLE-DATA-PROTOTYPE>\n"
            "                <VARIABLE-DATA-PROTOTYPE><SHORT-NAME>gauge</SHORT-NAME>\n"
            '                  <TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">'
            "/Acme/App/Types/Gauge</TYPE-TREF>\n"
            "                </VARIABLE-DATA-PROTOTYPE></DATA-ELEMENTS>\n"
            "              </SENDER-RECEIVER-INTERFACE>\n"
            "            </ELEMENTS></AR-PACKAGE>\n"
            "            <AR-PACKAGE><SHORT-NAME>Components</SHORT-NAME><ELEMENTS>\n"
            "              <APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>Sensor</SHORT-NAME><PORTS>\n"
            "                <P-PORT-PROTOTYPE><SHORT-NAME>pRatio</SHORT-NAME>\n"
            '                  <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">'
            "/Acme/App/Interfaces/IRatio</PROVIDED-INTERFACE-TREF>\n"
            "                </P-PORT-PROTOTYPE>\n"
            "              </PORTS>\n"
            "              <INTERNAL-BEHAVIORS><SWC-INTERNAL-BEHAVIOR>\n"
            "                <SHORT-NAME>SensorBehavior</SHORT-NAME>\n"
            "                <DATA-TYPE-MAPPING-REFS>\n"
            '                  <DATA-TYPE-MAPPING-REF DEST="DATA-TYPE-MAPPING-SET">'
            "/Acme/App/Maps/Set</DATA-TYPE-MAPPING-REF>\n"
            "                </DATA-TYPE-MAPPING-REFS>\n"
            "              </SWC-INTERNAL-BEHAVIOR></INTERNAL-BEHAVIORS>\n"
            "              </APPLICATION-SW-COMPONENT-TYPE>\n"
            "            </ELEMENTS></AR-PACKAGE>\n"
            "          </AR-PACKAGES>\n"
            "        </AR-PACKAGE>\n"
            "      </AR-PACKAGES>\n"
            "    </AR-PACKAGE>\n"
            "  </AR-PACKAGES>\n"
            "</AUTOSAR>\n"
        )

    @staticmethod
    def _pair_answer(kind: str, real):
        """One candidate answer for the pair's edge, in ``_walked_chain``'s signature."""

        def walked(walk, twin, fallback, *, certain):
            if kind == "actual":
                return real(walk, twin, fallback, certain=certain)
            if kind == "twin":
                return (twin,)
            return ()

        return walked

    @staticmethod
    def _set_answer(kind: str, real):
        """One candidate answer for the set's edge, in ``_mapping_set_targets``' signature."""

        def targets(mapping_set):
            if kind == "actual":
                return real(mapping_set)
            if kind == "both-sides":
                return tuple(
                    reference
                    for entry in mapping_set.maps
                    for reference in (entry.application_ref, entry.implementation_ref)
                )
            if kind == "application":
                return tuple(entry.application_ref for entry in mapping_set.maps)
            return tuple(entry.implementation_ref for entry in mapping_set.maps)

        return targets

    def test_no_alternative_answer_keeps_strictly_more_than_the_ones_the_walk_gives(
        self, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No alternative dominates the walk's answers, but on the rows of :data:`KNOWN_DOMINATED`; both seams are live."""
        from swcraft_tools.arxml_import import merge as merge_module
        from swcraft_tools.arxml_import import report as report_module
        from swcraft_tools.arxml_import.report import in_selected_package

        real_pair = merge_module._walked_chain
        real_set = report_module._mapping_set_targets
        root = tmp_path_factory.mktemp("mapping-set-differential")
        manifest = str(scaffold_import_project(root, "project") / "swcraft.yaml")
        source = root / "shape.arxml"
        selections = (("App",), ("App", "TreeT"), ("App", "TreeF"), ("App", "TreeT", "TreeF"))

        dominated: dict[str, list[str]] = {}
        pair_answers_that_differ = 0
        set_answers_that_differ = 0
        rows_where_the_pair_seam_is_live = 0
        rows_where_the_set_seam_is_live = 0
        for bare, identical, inside in itertools.product((True, False), repeat=3):
            source.write_text(self._shape(bare=bare, identical=identical, inside=inside), encoding="utf-8")
            for packages in selections:
                losses: dict[tuple[str, str], tuple[frozenset[str], frozenset[tuple[str, str]]]] = {}
                for pair_kind in self.PAIR_ANSWERS:
                    for set_kind in self.SET_ANSWERS:
                        monkeypatch.setattr(merge_module, "_walked_chain", self._pair_answer(pair_kind, real_pair))
                        monkeypatch.setattr(report_module, "_mapping_set_targets", self._set_answer(set_kind, real_set))
                        report = run_import(str(source), manifest, packages=list(packages), dry_run=True)
                        losses[(pair_kind, set_kind)] = (
                            frozenset(
                                entry.path
                                for entry in report.skip_entries
                                if in_selected_package(entry.path, set(packages))
                            ),
                            frozenset((record.target, record.cause) for record in report.unresolved_references),
                        )
                monkeypatch.setattr(merge_module, "_walked_chain", real_pair)
                monkeypatch.setattr(report_module, "_mapping_set_targets", real_set)

                actual = losses[("actual", "actual")]
                row = "/".join(
                    (
                        "bare" if bare else "physics",
                        "identical" if identical else "differing",
                        "inside" if inside else "outside",
                        "+".join(packages),
                    )
                )
                better = [
                    f"{pair_kind}&{set_kind}"
                    for pair_kind, set_kind in losses
                    if (pair_kind, set_kind) != ("actual", "actual")
                    and losses[(pair_kind, set_kind)][0] <= actual[0]
                    and losses[(pair_kind, set_kind)][1] <= actual[1]
                    and (losses[(pair_kind, set_kind)][0] < actual[0] or losses[(pair_kind, set_kind)][1] < actual[1])
                ]
                if better:
                    dominated[row] = better
                # Recorded PER ROW: an aggregate is satisfied by a seam live on ONE row.
                pair_here = len({losses[(kind, "actual")] for kind in self.PAIR_ANSWERS}) - 1
                set_here = len({losses[("actual", kind)] for kind in self.SET_ANSWERS}) - 1
                pair_answers_that_differ += pair_here
                set_answers_that_differ += set_here
                rows_where_the_pair_seam_is_live += 1 if pair_here else 0
                rows_where_the_set_seam_is_live += 1 if set_here else 0

        assert pair_answers_that_differ > 0
        assert set_answers_that_differ > 0
        # The measured minima, so a seam live on fewer rows is red rather than
        # absorbed by the totals above.
        assert rows_where_the_pair_seam_is_live >= self.MINIMUM_LIVE_PAIR_ROWS
        assert rows_where_the_set_seam_is_live >= self.MINIMUM_LIVE_SET_ROWS
        assert set(dominated) == self.KNOWN_DOMINATED, dominated
