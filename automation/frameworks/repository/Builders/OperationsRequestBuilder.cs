using System.Text.Json;

namespace QualityLifecycle.Automation.Builders;

public static class OperationsRequestBuilder
{
    public static HttpRequestMessage AnonymousGet(string name)
    {
        using var endpoints = JsonDocument.Parse(File.ReadAllText(
            Path.Combine(AppContext.BaseDirectory, "Input", "Operations.Json")));
        var path = endpoints.RootElement.GetProperty(name).GetString()
            ?? throw new InvalidOperationException("Missing operations endpoint.");
        return new HttpRequestMessage(HttpMethod.Get, path);
    }
}
