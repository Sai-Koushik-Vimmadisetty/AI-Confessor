# On AWS

`stack.yaml` creates one EC2 instance with a fixed address, automatic https and no SSH
port. The API key stays in Parameter Store, and only this instance can read it.

> The template passes `cfn-lint`, and its setup script passes `shellcheck`. It has not
> been deployed yet. The containers it starts have been tested.

It builds from the `main` branch on GitHub, so push first.

```bash
# 1. Store the key. The leading space keeps it out of your shell history.
 aws ssm put-parameter --type SecureString \
    --name /ai-confessor/anthropic-api-key --value "sk-ant-..."

# 2. Create everything
aws cloudformation deploy --stack-name ai-confessor --template-file aws/stack.yaml \
    --capabilities CAPABILITY_IAM

# 3. Get the address. The first build takes several minutes.
aws cloudformation describe-stacks --stack-name ai-confessor --query 'Stacks[0].Outputs'
```

With no domain it uses a free `sslip.io` name made from the server's IP address. It keeps
working across restarts, unlike a quick tunnel. Many people share that domain, so its
certificate can occasionally be refused. With your own domain, add
`--parameter-overrides SiteAddress=confessor.example.com` and point the domain at the
`PointYourDomainHere` address.

- **Update:** open the shell from the outputs, then
  `cd /opt/confessor && sudo git pull && sudo docker compose up -d --build`
- **If it doesn't come up:** `sudo cat /var/log/confessor-setup.log`
- **Remove it all:** `aws cloudformation delete-stack --stack-name ai-confessor`

The instance costs money for as long as it exists, and so does the model. The stack caps
replies at 500 a day. Change that with `DailyTurnLimit`.
