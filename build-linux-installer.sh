#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: ./build-linux-installer.sh [--build] [--python PATH] [--output-dir DIR]
                                  [--check-only] [-h|--help]

Build the Linux x86-64 Debian package using an existing Python environment.
Running without arguments displays this help and does not build anything.

Required arguments:
  None. Use --build to build with defaults, or specify a build option.

Options:
  --build           Build using defaults when no other build option is needed.
  --python PATH     Python executable. Defaults to the active virtual environment,
                    then the repository's .venv, then python3 on PATH.
  --output-dir DIR  Package output directory. Defaults to server/dist/linux-deb
                    in the repository; relative paths are relative to the
                    current working directory. Existing packages are not replaced.
  --check-only      Check prerequisites without building a package; cannot be
                    combined with --build.
  -h, --help        Display this help without checking prerequisites.

Build prerequisites:
  Linux x86-64 or WSL x86-64; Python 3.12+ with the server[linux-bundle]
  dependencies and a loadable unixODBC runtime; dpkg-deb, GCC, Make, and Maven
  using a JDK 17 or newer. The script does not install dependencies.

Examples (from the repository root):
  ./build-linux-installer.sh --build
  ./build-linux-installer.sh --python "$HOME/mes-ai-build-venv/bin/python"
  ./build-linux-installer.sh --python "$HOME/mes-ai-build-venv/bin/python" --check-only
  ./build-linux-installer.sh --output-dir "$HOME/mes-ai-packages"

The package requires glibc at least as new as the build machine's.
If the script is not executable, run it with bash or use chmod +x first.
EOF
}

fail() {
    printf 'Error: %s\n' "$*" >&2
    exit 1
}

if (($# == 0)); then
    usage
    exit 0
fi

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
python=
output_dir="$root/server/dist/linux-deb"
check_only=false
build_requested=false

while (($#)); do
    case "$1" in
        --python|--output-dir)
            option=$1
            (($# >= 2)) || fail "$option requires a value."
            [[ -n $2 && $2 != --* ]] || fail "$option requires a value."
            if [[ $option == --python ]]; then
                python=$2
            else
                output_dir=$2
            fi
            shift 2
            ;;
        --build) build_requested=true; shift ;;
        --check-only) check_only=true; shift ;;
        -h|--help) usage; exit 0 ;;
        *) fail "Unknown option: $1. Use --help for usage." ;;
    esac
done

if $build_requested && $check_only; then
    fail "--build cannot be combined with --check-only."
fi

[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] ||
    fail "Building the package requires Linux x86-64 or WSL x86-64."

if [[ -z $python ]]; then
    if [[ -n ${VIRTUAL_ENV:-} ]]; then
        python=$VIRTUAL_ENV/bin/python
    elif [[ -x $root/.venv/bin/python ]]; then
        python=$root/.venv/bin/python
    else
        python=python3
    fi
fi
selected_python=$python
python=$(command -v -- "$selected_python") || fail "Python executable not found: $selected_python"

for tool in dpkg-deb gcc make mvn; do
    command -v "$tool" >/dev/null || fail "Required build tool not found: $tool."
done

if ! "$python" - "$root/server/pyproject.toml" <<'PY'
import importlib.metadata as metadata
import platform
import re
import struct
import sys

if sys.platform != "linux" or platform.machine().lower() not in {"x86_64", "amd64"} or struct.calcsize("P") != 8:
    sys.exit("A 64-bit Linux x86-64 Python interpreter is required.")
if sys.version_info < (3, 12):
    sys.exit("Python 3.12 or newer is required.")
libc, glibc = platform.libc_ver()
if libc != "glibc" or not re.fullmatch(r"\d+\.\d+", glibc):
    sys.exit("Unable to determine the build system's glibc version.")
import tomllib
try:
    from packaging.requirements import Requirement
    from packaging.specifiers import SpecifierSet
    from packaging.utils import canonicalize_name
except ImportError as exc:
    sys.exit(f"Missing build dependency: {exc}")

with open(sys.argv[1], "rb") as source:
    project = tomllib.load(source)["project"]
if not SpecifierSet(project["requires-python"]).contains(
    ".".join(map(str, sys.version_info[:3])), prereleases=True
):
    sys.exit(f"Python {sys.version.split()[0]} does not satisfy {project['requires-python']}.")

problems = []
checked_extras = set()
project_name = canonicalize_name(project["name"])

def check(requirements, extra_context=""):
    for text in requirements:
        requirement = Requirement(text)
        if requirement.marker and not requirement.marker.evaluate({"extra": extra_context}):
            continue
        name = canonicalize_name(requirement.name)
        if name == project_name:
            for extra in requirement.extras:
                key = (name, canonicalize_name(extra))
                if key not in checked_extras:
                    checked_extras.add(key)
                    check(project["optional-dependencies"][extra])
            continue
        try:
            distribution = metadata.distribution(requirement.name)
        except metadata.PackageNotFoundError:
            problems.append(f"  {text}: not installed")
            continue
        if not requirement.specifier.contains(distribution.version):
            problems.append(f"  {text}: installed version is {distribution.version}")
        available = {canonicalize_name(value) for value in distribution.metadata.get_all("Provides-Extra", [])}
        for extra in requirement.extras:
            normalized = canonicalize_name(extra)
            if normalized not in available:
                problems.append(f"  {text}: installed distribution does not provide {extra}")
                continue
            key = (name, normalized)
            if key not in checked_extras:
                checked_extras.add(key)
                check(distribution.requires or [], extra)

check(project["dependencies"])
check(project["optional-dependencies"]["linux-bundle"])
if problems:
    sys.exit("Missing or incompatible Linux bundle dependencies:\n" + "\n".join(problems))
try:
    import pyodbc
except (ImportError, OSError) as exc:
    sys.exit(f"Cannot load pyodbc or its unixODBC runtime: {exc}")
print(f"Python {sys.version.split()[0]} (64-bit): server bundle dependencies found.")
PY
then
    fail "Python dependency checks failed. Install with: \"$python\" -m pip install -e \"$root/server[linux-bundle]\""
fi

"$python" -m pip check || fail "The selected Python environment has inconsistent or missing dependencies."

if ! maven_output=$(mvn --batch-mode --version 2>&1); then
    printf '%s\n' "$maven_output" >&2
    fail "Maven could not start."
fi
java_major=
java_home=
while IFS= read -r line; do
    if [[ $line =~ Java[[:space:]]version:[[:space:]]*([0-9]+).*runtime:[[:space:]]*(.*) ]]; then
        java_major=${BASH_REMATCH[1]}
        java_home=${BASH_REMATCH[2]%$'\r'}
        break
    fi
done <<< "$maven_output"
[[ -n $java_major && -n $java_home ]] || fail "Could not determine the JDK used by Maven: $maven_output"
[[ $java_major -ge 17 && -x $java_home/bin/javac ]] ||
    fail "Maven must use a JDK 17 or newer; its reported Java runtime is $java_home (major version $java_major)."
printf 'Maven is using JDK %s at %s.\n' "$java_major" "$java_home"

if $check_only; then
    printf 'Linux installer build prerequisites passed.\n'
    exit 0
fi

printf 'Building a fresh Linux x86-64 Debian package...\n'
"$python" "$root/server/scripts/build_linux_deb.py" --output-dir "$output_dir"
