
authmux() {
  [[ "$*" != "exec -- aws sts get-caller-identity --output json" ]] || return 0
  [[ "$1 $2 $3 $4" == "exec -- aws ecs" ]] || return 90
  shift 4
  case "$1" in
    describe-services) cat "$FIXTURES/services.json" ;;
    describe-task-definition)
      while [[ "$1" != --task-definition ]]; do shift; done
      cat "$FIXTURES/current-$2.json" ;;
    *) return 91 ;;
  esac
}
uv() { shift 4; "$TEST_PYTHON" "$@"; }
