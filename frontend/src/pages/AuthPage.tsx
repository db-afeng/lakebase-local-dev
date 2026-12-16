import {
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
  Label,
  Textarea,
} from '@databricks/appkit-ui/react';
import { LoaderCircle, LogIn, Store, TriangleAlert, UserPlus } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { loginApi, signupApi } from '@/lib/api';
import { useApp } from '@/lib/store';

type Mode = 'login' | 'signup';

const tabClass = (active: boolean) =>
  `flex-1 rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
    active ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground'
  }`;

export function AuthPage() {
  const { signIn } = useApp();
  const [mode, setMode] = useState<Mode>('login');
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [address, setAddress] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  const changeMode = (next: Mode) => {
    setMode(next);
    setError('');
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitting(true);
    setError('');
    try {
      const account =
        mode === 'signup'
          ? await signupApi({ name, email, address: address.trim() || null })
          : await loginApi(email);
      signIn(account);
    } catch (e) {
      setError((e as Error).message || (mode === 'login' ? 'Unable to log in' : 'Unable to create account'));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-6 bg-background px-4 py-10">
      <div className="flex flex-col items-center gap-2 text-center">
        <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-primary text-primary-foreground">
          <Store className="h-7 w-7" />
        </div>
        <h1 className="text-2xl font-bold">Welcome to DataCart</h1>
        <p className="text-muted-foreground">Sign in to shop, manage your cart, and view your orders.</p>
      </div>

      <Card className="w-full max-w-md">
        <CardHeader className="space-y-4">
          <div className="flex gap-1 rounded-lg bg-muted p-1" role="group" aria-label="Account access">
            <button
              type="button"
              aria-pressed={mode === 'login'}
              className={tabClass(mode === 'login')}
              onClick={() => changeMode('login')}
            >
              Log in
            </button>
            <button
              type="button"
              aria-pressed={mode === 'signup'}
              className={tabClass(mode === 'signup')}
              onClick={() => changeMode('signup')}
            >
              Sign up
            </button>
          </div>
          <div className="space-y-1">
            <CardTitle>{mode === 'login' ? 'Welcome back' : 'Create your account'}</CardTitle>
            <CardDescription>
              {mode === 'login'
                ? 'Enter the email associated with your account.'
                : 'Your address is optional and can be changed at checkout.'}
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent>
          <form className="space-y-4" onSubmit={(event) => void submit(event)}>
            {error && (
              <p
                role="alert"
                className="flex items-start gap-2 rounded-md border border-destructive/40 p-3 text-sm text-destructive"
              >
                <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" /> {error}
              </p>
            )}
            {mode === 'signup' && (
              <div className="space-y-1">
                <Label htmlFor="signup-name">Name</Label>
                <Input
                  id="signup-name"
                  autoComplete="name"
                  maxLength={100}
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </div>
            )}
            <div className="space-y-1">
              <Label htmlFor="account-email">Email</Label>
              <Input
                id="account-email"
                type="email"
                autoComplete="email"
                maxLength={255}
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            {mode === 'signup' && (
              <div className="space-y-1">
                <Label htmlFor="signup-address">
                  Address <span className="font-normal text-muted-foreground">(optional)</span>
                </Label>
                <Textarea
                  id="signup-address"
                  autoComplete="street-address"
                  maxLength={1000}
                  rows={3}
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                />
              </div>
            )}
            <Button type="submit" className="w-full" size="lg" disabled={submitting}>
              {submitting ? (
                <>
                  <LoaderCircle className="h-4 w-4 animate-spin" /> Please wait…
                </>
              ) : mode === 'login' ? (
                <>
                  <LogIn className="h-4 w-4" /> Log in
                </>
              ) : (
                <>
                  <UserPlus className="h-4 w-4" /> Create account
                </>
              )}
            </Button>
          </form>
          <p className="mt-4 text-center text-xs text-muted-foreground">
            No password is required for this workshop demo.
          </p>
        </CardContent>
      </Card>
    </main>
  );
}
