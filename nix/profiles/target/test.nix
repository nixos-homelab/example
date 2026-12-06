{ ... }:
{ ... }:
{
  # The test instances of the NAS, logged in to as admin with the password "test".
  # root needs nothing: the NixOS test driver gives it an empty password.
  config.users.users = {
    admin = {
      password = "test";
      hashedPasswordFile = null;
    };
  };
}
