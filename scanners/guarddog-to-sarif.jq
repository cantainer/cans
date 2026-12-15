# GuardDog's JSON report (guarddog ECOSYSTEM scan DIR --output-format json) as SARIF 2.1.0,
# for `cant scan` (scanners/guarddog.toml). GuardDog 3 writes no SARIF itself.
#
# - `threat-*` rules: suspicious code, level "warning".
# - `capability-*` rules: what the code can do (read files, spawn processes), level "note".
# - Other rules (metadata checks): "warning".
# - Each entry of `errors` (a rule that couldn't run) becomes an "error" result, so a scan that
#   didn't finish never reads as clean.

def level($rule):
  if ($rule | startswith("threat-")) then "warning"
  elif ($rule | startswith("capability-")) then "note"
  else "warning" end;

def location:
  (.location // "") as $loc
  | ($loc | capture("^(?<file>.*):(?<line>[0-9]+)$") // {file: $loc, line: null})
  | if .file == "" then []
    else [{physicalLocation: ({artifactLocation: {uri: .file}}
           + (if .line then {region: {startLine: (.line | tonumber)}} else {} end))}]
    end;

{
  version: "2.1.0",
  "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
  runs: [{
    tool: {driver: {
      name: "guarddog",
      informationUri: "https://github.com/DataDog/guarddog",
      rules: [(.results // {}) | keys[] | {id: .}]
    }},
    results: (
      [(.results // {}) | to_entries[] | .key as $rule | .value
        | if type == "array" then
            .[] | {ruleId: $rule, level: level($rule),
                   message: {text: ((.message // $rule) + (if .match then ": " + .match else "" end))},
                   locations: location}
          elif type == "string" and . != "" then
            {ruleId: $rule, level: level($rule), message: {text: .}}
          else empty end]
      + [(.errors // {}) | to_entries[]
          | {ruleId: ("guarddog-error/" + .key), level: "error",
             message: {text: ("the rule didn't run: " + (.value | tostring))}}]
    )
  }]
}
