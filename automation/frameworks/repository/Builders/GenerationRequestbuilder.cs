using QualityLifecycle.Automation.Utilities;
using System.Net.Http.Json;
using QualityLifecycle.Automation.Models;
namespace QualityLifecycle.Automation.Builders;

public static class GenerationRequestBuilder
{
    public static HttpRequestMessage Build(string description, bool authenticated)
    {
        var fixture = RoleAccessFixtureUtility.Read("automation");
        var target = fixture.AllowedBody.GetProperty("generation_target").GetString()
            ?? throw new InvalidOperationException("Missing automation generation target.");
        var request = new HttpRequestMessage(HttpMethod.Post, fixture.AllowedPath)
        {
            Content = JsonContent.Create(new GenerationRequestModel(description, target))
        };
        if (authenticated)
            AuthenticationUtility.Apply(request);
        return request;
    }
}
