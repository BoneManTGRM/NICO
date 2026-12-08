cmake_minimum_required(VERSION 3.16)
project(nico_coverage_verify LANGUAGES C CXX)

add_library(nico_coverage_reader STATIC src/reader.c)
set_target_properties(nico_coverage_reader PROPERTIES
    C_STANDARD 17 C_STANDARD_REQUIRED YES C_EXTENSIONS NO)
target_include_directories(nico_coverage_reader PUBLIC src)

add_executable(nico-coverage-verify src/main.cpp)
set_target_properties(nico-coverage-verify PROPERTIES
    CXX_STANDARD 17 CXX_STANDARD_REQUIRED YES CXX_EXTENSIONS NO)
target_link_libraries(nico-coverage-verify PRIVATE nico_coverage_reader)

if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(nico_coverage_reader PRIVATE -Wall -Wextra -Wpedantic)
endif()
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(nico-coverage-verify PRIVATE -Wall -Wextra -Wpedantic)
endif()

option(NICO_COVERAGE_REQUIRE_BASELINE "Require the approved retained-run qualification test" OFF)
if(NICO_COVERAGE_REQUIRE_BASELINE)
    enable_testing()
    set(NICO_COVERAGE_BASELINE_INPUT "" CACHE FILEPATH "Approved read-only retained coverage export")
    set(NICO_COVERAGE_BASELINE_INPUT_SHA256 "" CACHE STRING "Approved export digest")
    set(NICO_COVERAGE_BASELINE_COUNTS_SHA256 "" CACHE STRING "Digest of independently derived expected output")
    if(NOT IS_ABSOLUTE "${NICO_COVERAGE_BASELINE_INPUT}"
       OR NOT EXISTS "${NICO_COVERAGE_BASELINE_INPUT}"
       OR IS_DIRECTORY "${NICO_COVERAGE_BASELINE_INPUT}"
       OR IS_SYMLINK "${NICO_COVERAGE_BASELINE_INPUT}"
       OR "${NICO_COVERAGE_BASELINE_INPUT}" MATCHES "[;\r\n]")
        message(FATAL_ERROR "Approved retained coverage export required")
    endif()
    foreach(pin IN ITEMS NICO_COVERAGE_BASELINE_INPUT_SHA256 NICO_COVERAGE_BASELINE_COUNTS_SHA256)
        string(LENGTH "${${pin}}" pin_length)
        if(NOT pin_length EQUAL 64 OR NOT "${${pin}}" MATCHES "^[a-f0-9]+$")
            message(FATAL_ERROR "Missing or invalid approved coverage baseline digest")
        endif()
    endforeach()
    add_test(NAME nico_coverage_retained_baseline
        COMMAND "${CMAKE_COMMAND}"
            "-DVERIFIER=$<TARGET_FILE:nico-coverage-verify>"
            "-DINPUT=${NICO_COVERAGE_BASELINE_INPUT}"
            "-DINPUT_SHA256=${NICO_COVERAGE_BASELINE_INPUT_SHA256}"
            "-DCOUNTS_SHA256=${NICO_COVERAGE_BASELINE_COUNTS_SHA256}"
            -P "${CMAKE_CURRENT_SOURCE_DIR}/VerifyRetainedBaseline.cmake")
    set_tests_properties(nico_coverage_retained_baseline PROPERTIES TIMEOUT 25)
endif()
