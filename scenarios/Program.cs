using System.Text.Json;
using System.Text.Json.Serialization;

if (args.Length != 1)
{
    Console.Error.WriteLine("Usage: ScenarioPreflight <request.json>");
    return 2;
}

const int maxRequestBytes = 4096;
var json = new JsonSerializerOptions
{
    PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
    UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
    AllowDuplicateProperties = false,
    RespectRequiredConstructorParameters = true,
    RespectNullableAnnotations = true,
    MaxDepth = 4
};

try
{
    using var file = File.OpenRead(args[0]);
    var bytes = new byte[maxRequestBytes + 1];
    int count = file.ReadAtLeast(bytes, bytes.Length, false);
    if (count > maxRequestBytes)
        throw new InvalidDataException("Request exceeds 4096 UTF-8 bytes.");

    var payload = bytes.AsSpan(0, count);
    if (payload.StartsWith("\uFEFF"u8))
        payload = payload[3..];

    var request = JsonSerializer.Deserialize<ScenarioRequest>(payload, json)
        ?? throw new InvalidDataException("Request must be a JSON object.");
    request.Validate();
    Console.WriteLine(JsonSerializer.Serialize(request, json));
    return 0;
}
catch (Exception error) when (error is JsonException or InvalidDataException or IOException or UnauthorizedAccessException or ArgumentException)
{
    Console.Error.WriteLine(error.Message);
    return 1;
}

sealed record ScenarioRequest(
    int EftBuild,
    string Map,
    Participant First,
    Participant Second,
    int SpawnTimeoutSeconds,
    int ObserveSeconds,
    int CleanupTimeoutSeconds)
{
    public void Validate()
    {
        if (EftBuild != 48982 || Map != "factory4_day")
            throw new InvalidDataException("Expected EFT build 48982 and map factory4_day.");

        First.Validate();
        Second.Validate();
        if (First.Role == Second.Role)
            throw new InvalidDataException("Use participants from two different factions.");
        if (First.Position == Second.Position)
            throw new InvalidDataException("Use two distinct positions.");
        if (SpawnTimeoutSeconds is < 1 or > 120 || ObserveSeconds is < 1 or > 120
            || CleanupTimeoutSeconds is < 1 or > 120)
            throw new InvalidDataException("Every timeout and the observation duration must be 1–120 seconds.");
    }
}

sealed record Participant(string Role, string Difficulty, Position Position)
{
    public void Validate()
    {
        if (Role is not ("assault" or "pmcBEAR" or "pmcUSEC"))
            throw new InvalidDataException("Role must be assault, pmcBEAR, or pmcUSEC.");
        if (Difficulty is not ("easy" or "normal" or "hard" or "impossible"))
            throw new InvalidDataException("Difficulty must be easy, normal, hard, or impossible.");
        if (!float.IsFinite(Position.X) || !float.IsFinite(Position.Y) || !float.IsFinite(Position.Z))
            throw new InvalidDataException("Each coordinate must be finite at Unity float precision.");
    }
}

sealed record Position(float X, float Y, float Z);
