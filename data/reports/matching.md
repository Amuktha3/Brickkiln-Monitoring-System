# SKDB <-> APAD matching

SKDB unique kilns: 60,265 | APAD corrected kilns: 22,459 | candidate radius 100 m

## Match status (SKDB side)

match_status
unmatched      41333
matched        18875
matched_far       54
ambiguous          3


APAD-only kilns (no unambiguous SKDB partner): 3,527

APAD kilns matched one-to-one: 18,929 of 22,459 (84.3%)

## Match distance (unambiguous)

count    18929.0
mean         6.4
std          5.8
min          0.1
50%          5.4
90%         10.7
95%         13.2
max         99.9


## Type agreement (unambiguous matches)

skdb_class  CFCBK  FCBK  Zigzag
apad_type                      
FCBK          352  9174    1652
ZZ             23   590    7138


type_agreement
agree         16312
disagree       2265
compatible      352


`compatible` = APAD FCBK vs SKDB CFCBK (APAD has no CFCBK class). `disagree` cases are candidates for technology conversion or label error - check them in the time series.
