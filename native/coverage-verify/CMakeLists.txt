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
