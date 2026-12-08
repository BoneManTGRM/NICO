# Inputs are from the approved immutable qualification package, not a live export.
if(NOT IS_ABSOLUTE "${INPUT}" OR NOT EXISTS "${INPUT}"
   OR IS_DIRECTORY "${INPUT}" OR IS_SYMLINK "${INPUT}")
    message(FATAL_ERROR "Retained coverage baseline input unavailable")
endif()
file(SIZE "${INPUT}" input_size)
if(input_size LESS 1 OR input_size GREATER 16777216)
    message(FATAL_ERROR "Retained coverage baseline size is invalid")
endif()
file(SHA256 "${INPUT}" digest)
if(NOT digest STREQUAL INPUT_SHA256)
    message(FATAL_ERROR "Retained coverage baseline digest mismatch")
endif()
execute_process(
    COMMAND "${VERIFIER}"
    INPUT_FILE "${INPUT}"
    OUTPUT_VARIABLE counts
    ERROR_QUIET
    RESULT_VARIABLE result
    TIMEOUT 15)
if(NOT result STREQUAL "0")
    message(FATAL_ERROR "Coverage verifier did not reconcile the retained baseline")
endif()
string(SHA256 digest "${counts}")
if(NOT digest STREQUAL COUNTS_SHA256)
    message(FATAL_ERROR "Coverage comparison does not match the independently approved counts")
endif()
