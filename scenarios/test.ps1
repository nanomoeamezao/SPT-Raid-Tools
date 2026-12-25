$ErrorActionPreference = 'Stop'
$exe = "$PSScriptRoot\bin\Release\net10.0\ScenarioPreflight.exe"
$requestPath = "$PSScriptRoot\obj\scenario-test-$([guid]::NewGuid().ToString('N')).json"
$request = @'
{
  "eftBuild": 48982,
  "map": "factory4_day",
  "first": {"role": "assault", "difficulty": "normal", "position": {"x": 1, "y": 2, "z": 3}},
  "second": {"role": "pmcBEAR", "difficulty": "normal", "position": {"x": 4, "y": 5, "z": 6}},
  "spawnTimeoutSeconds": 45,
  "observeSeconds": 20,
  "cleanupTimeoutSeconds": 20
}
'@

try {
    [IO.File]::WriteAllText($requestPath, $request, [Text.UTF8Encoding]::new($true))
    $result = & $exe $requestPath | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or $result.eftBuild -ne 48982 -or $result.second.role -ne 'pmcBEAR' -or
        $result.first.position.z -ne 3) {
        throw 'Valid request did not produce the expected plan'
    }

    $invalidRequests = @{
        'Different game build' = $request.Replace('48982', '48981')
        'Unsupported map' = $request.Replace('factory4_day', 'factory4_night')
        'Unknown role' = $request.Replace('pmcBEAR', 'pmcBot')
        'Same faction' = $request.Replace('pmcBEAR', 'assault')
        'Same position' = $request.Replace('"x": 4, "y": 5, "z": 6', '"x": 1, "y": 2, "z": 3')
        'Missing coordinate' = $request.Replace(', "z": 6', '')
        'Float overflow' = $request.Replace('"x": 4', '"x": 1e40')
        'Unknown field' = $request.Replace('"eftBuild": 48982,', '"eftBuild": 48982, "enabled": true,')
        'Duplicate field' = $request.Replace('"eftBuild": 48982,', '"eftBuild": 48982, "eftBuild": 48982,')
        'Invalid timeout' = $request.Replace('"spawnTimeoutSeconds": 45', '"spawnTimeoutSeconds": 121')
        'Oversized input' = $request + (' ' * 4096)
    }
    foreach ($case in $invalidRequests.GetEnumerator()) {
        [IO.File]::WriteAllText($requestPath, $case.Value)
        $output = & $exe $requestPath 2>$null
        if ($LASTEXITCODE -ne 1 -or $output) {
            throw "Expected failure with no plan for '$($case.Key)'"
        }
    }
    Write-Output "Passed $($invalidRequests.Count + 1) scenario input checks."
} finally {
    Remove-Item -LiteralPath $requestPath -ErrorAction SilentlyContinue
}
